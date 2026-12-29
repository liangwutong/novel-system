"""J07. V02 adjudicates a single trial without inventing V01 changes."""

from dataclasses import replace

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.verify.review.protocol import Comparison, Lookup, Pass, Reference, Rewrite
from novel.workflow import graph

KEY = RoundKey("V02", "trial")


def packet(screen, permit, draft, version, issues, compiled, task):
    src = draft.job
    req = replace(
        src.request,
        task_id=task,
        request_id=f"试稿核验{task}",
        payload={
            "writer": draft.fingerprint,
            "permit": permit.approval,
            "text": version.text.sha256,
        },
    )
    mark = RecordRef(req.book_id, "试稿", src.request.task_id, draft.scene.revision)
    rows = tuple(p for p in version.paragraphs if p.end > p.start)
    directory = [dict(责任号=n, 段号=p.number) for n, p in enumerate(rows, 1)]
    basis = [
        dict(项号=i, 依据编号=i, 要求=item, 涉及原句=[q.quote for q in quotes])
        for i, (item, quotes) in enumerate(issues, 1)
    ]
    before = tuple(
        replace(b, slot="前态", trim="keep")
        for b in compiled.manifest
        if b.slot in ("现场", "规则", "本书原段", "接缝")
    )
    check(
        all(
            b.purpose in (None, "review") and (b.audience is None or "V02" in b.audience)
            for b in before
        ),
        "trial_evidence_denied",
    )

    blocks = (
        Block(
            "模式",
            "逐项核验一份试稿。逐条给出通过、补查证据或返修正文。首项通过须引末段。按目录填全覆盖及每项范围，"
            "依据仅填类型为依据、编号等于项号的一项，原句给材料别号本稿、段号及同段逐字唯一引句。"
            "不可把意向、转述当完成。确系纯遗漏且查遍全稿方可在返修项不列引句。"
            "返修须列全部已查范围和连续最小范围。失效前提留空，有待查处须补查证据。",
            mark,
        ),
        Block("责任目录", canonical(dict(本稿=directory, 待核=basis)), mark, "private"),
        *(
            Block("原文", q.quote, q, "draft")
            for p in rows
            for q in (version.excerpt(p.number, 0, p.number, p.end - p.start),)
        ),
        Block("视角", src.viewpoint, mark),
        Block(
            "前态",
            canonical(dict(起点=draft.scene.start, 任务=draft.scene.required)),
            mark,
            "private",
        ),
        *before,
        *(
            Block("前态", q.quote, q, "private")
            for _, qs in issues
            for q in qs
            if q.source.branch is None
        ),
    )
    route = screen.gateway.route_for(KEY, screen.profile)
    return Job(
        req,
        ReplySchema(KEY, Comparison, route=route),
        blocks,
        screen.receiver,
        "review",
        src.viewpoint,
        src.cutoff,
        src.moment,
        chapter=src.chapter,
        scene=src.scene,
        profile=screen.profile,
    )


def decide(value, version, total):
    rows = [p.number for p in version.paragraphs if p.end > p.start]
    coverage = list(range(1, len(rows) + 1))
    check(value.覆盖 == coverage and len(value.逐项裁定) == total, "incomplete_trial_review")
    status = "clear"
    for n, item in enumerate(value.逐项裁定, 1):
        check(
            isinstance(item, (Pass, Lookup, Rewrite))
            and not item.失效前提
            and item.项号 == n
            and item.范围 == coverage
            and item.依据 == [Reference(类型="依据", 编号=n)]
            and bool(item.待查处) == isinstance(item, Lookup),
            "wrong_trial_issue",
        )
        scope = coverage
        if isinstance(item, Rewrite):
            scope = item.最小范围
            check(
                item.已查范围 == coverage
                and scope
                and set(scope) <= set(coverage)
                and scope == list(range(scope[0], scope[-1] + 1)),
                "wrong_trial_range",
            )
            if status == "clear":
                status = "reject"
        elif isinstance(item, Lookup):
            status = "pending"
        check(item.原句 or isinstance(item, Rewrite), "missing_trial_quote")
        if n == 1 and isinstance(item, Pass):
            check(any(q.段号 == rows[-1] for q in item.原句), "missing_stop_evidence")
        for q in item.原句:
            check(
                q.材料别号 == "本稿"
                and q.段号 in rows
                and rows.index(q.段号) + 1 in scope
                and q.引句.strip()
                and "\n" not in q.引句
                and "\r" not in q.引句
                and len(version.locate(q.段号, q.引句).candidates) == 1,
                "wrong_trial_quote",
            )
    return status


def adjudicate(screen, job, ver, total, fence):
    gw, req = screen.gateway, job.request
    db = gw.service.db
    frozen = gw.prepare(job).frozen.fingerprint
    mark = RecordRef(req.book_id, "试稿核验_" + frozen, req.task_id, 1)

    def valid(value):
        try:
            decide(value, ver, total)
            return True
        except ValueError:
            return False

    def save(c, head, answer, ref):
        check(fence(c), "stale_trial")
        return Change(head, (mark,))

    row = db.read(lambda c: graph.current(c, req.book_id, req.task_id))
    check(
        row["kind"] == "check"
        and row["acceptance"] == "V02"
        and row["chapter"] == job.chapter
        and row["run_id"] == req.run_id
        and row["snapshot_id"] == req.expected.snapshot_id,
        "wrong_trial_task",
    )
    if row["state"] != "done":
        submit(gw, job, screen.claim, expected=frozen, check=valid, write=save)

    def restore(c):
        task = graph.current(c, req.book_id, req.task_id)
        check(
            task["state"] == "done"
            and c.execute(
                """SELECT 1 FROM receipts WHERE book_id=? AND task_id=? AND operation='dispatch'
               AND request_id=? AND json_extract(outputs,'$[0][1]')=?""",
                (req.book_id, req.task_id, req.request_id, mark.category),
            ).fetchone(),
            "wrong_trial_review",
        )
        raw = journal.selected(c, req.book_id, req.task_id, task["result_ref"], KEY)
        return decide(Comparison.model_validate_json(raw), ver, total), task["result_ref"]

    return db.read(restore)
