"""E03. Assemble independent evidence first. Only comparison receives the plan and extraction."""

import json
import re
from dataclasses import dataclass

from novel.core.material import Citation, RecordRef, Span
from novel.core.material.model import check, digest
from novel.memory import opening, transfer
from novel.planning import chapter, ending, scale
from novel.planning.actions.routes import select
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.verify import extract
from novel.verify.extract.materials import seam
from novel.writing.release.projection import Assignment

from .checklist import Issue, agenda, risk
from .protocol import Reading, guide


@dataclass(frozen=True, repr=False)
class Context:
    aggregate: extract.Aggregate
    independent: bool
    viewpoint: str
    moment: int
    issues: tuple[Issue, ...]
    basis: dict[int, str]
    premises: dict[int, str]
    before: dict[str, Citation]
    terms: dict[str, Citation]
    access: tuple[dict, ...]
    duties: tuple[str, ...]
    terminal: bool
    guidance: str
    scenes: tuple[dict, ...] = ()
    routes: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, repr=False)
class Packet:
    blocks: tuple[Block, ...]
    mode: str
    aggregate: extract.Aggregate
    coverage: dict[int, Span]
    sources: dict[str, dict[int, str]]
    issues: tuple[Issue, ...]
    basis: dict[int, str]
    premises: dict[int, str]
    changes: dict[int, extract.Located]
    viewpoint: str
    moment: int
    origins: dict[str, Citation]


def _assignment(c, b, draft):
    m = draft.manifest
    parent = draft.parent
    if "selection" in m:
        from novel.writing.select.evidence import chosen

        first = chosen(c, b, m["calls"][0]["task"])
        check(
            first["branch"] == draft.branch and first["assignment"] == m["assignment"],
            "wrong_assignment",
        )
        parent = first["trial_root"]
    row = c.execute(
        """SELECT r.response,d.content FROM release_steps r
        JOIN tasks t USING(book_id,task_id,parent)
        JOIN dispatch_replies d USING(book_id,task_id,result_ref)
        WHERE r.book_id=? AND r.parent=? AND r.scene=? AND r.writer=? AND r.result_ref=? AND r.context=?
        AND t.state='done' AND t.result_ref=r.result_ref AND d.status='accepted'""",
        (b, parent, m["scene"], m["original"], m["assignment"], m["context"]),
    ).fetchone()
    check(
        row and row["content"] and canonical(json.loads(row["content"])) == row["response"],
        "missing_assignment",
    )
    return Assignment.model_validate_json(row["response"]).给主笔的任务


def prepare(c, store, snapshot, parent, *, questions=(), aggregate=None, orig=None):
    """orig is the unmodified E01 receipt already read by Chain on this same connection."""
    saved = extract.results(c, store, snapshot, parent) if orig is None else orig
    if aggregate is None:
        aggregate = saved
    else:
        check(
            aggregate.candidate == saved.candidate and aggregate.coverage == saved.coverage,
            "changed_review_candidate",
        )
        digest(aggregate.digest)
        check(aggregate == saved or aggregate.digest != saved.digest, "changed_aggregate")
    draft = aggregate.candidate
    plan = chapter.results(c, snapshot)
    check(
        plan.task == parent == draft.parent
        and draft.version.text.source.owner_id == snapshot.book_id
        and draft.branch == plan.branch
        and draft.manifest["plan"] == plan.receipt
        and draft.chapter == plan.chapter == snapshot.last_chapter + 1
        and draft.manifest["scene"] == 1,
        "wrong_review_scope",
    )
    permit = ending.active(c, snapshot, plan.permit) if plan.permit else None
    groups = ()
    scenes = plan.proposal.场次与候选材料编号
    if "segments" in draft.manifest:
        from novel.verify import coverage

        groups = coverage.groups(c, store, snapshot, draft)
        check(groups[-1].unit.last == len(scenes), "wrong_review_scope")
        voices = {g.viewpoint for g in groups}
        viewpoint = groups[0].viewpoint if len(voices) == 1 else "分场"
        # The gateway ceiling must admit every packet. The actual clock is per paragraph.
        moment = max(g.moment for g in groups)
        assignment = tuple(_assignment(c, snapshot.book_id, g.part.candidate) for g in groups)
    else:
        check(
            len(scenes) == 1
            or (
                "selection" in draft.manifest
                and plan.trial_end == len(scenes)
                and len({s.视角 for s in scenes}) == 1
            ),
            "wrong_review_scope",
        )
        calls = draft.manifest["calls"]
        first = calls[0]
        viewpoint, moment = first["viewpoint"], first["moment"]
        check(
            viewpoint
            and type(moment) is int
            and all((x["viewpoint"], x["moment"]) == (viewpoint, moment) for x in calls),
            "wrong_viewpoint",
        )
        assignment = _assignment(c, snapshot.book_id, draft)

    view = transfer.trial(c, store, snapshot, plan, aggregate, groups=groups)

    archive = opening.planning(c, snapshot)
    records = {r.id: r for r in archive.records}
    happened = (
        set() if groups else {r.id for r in opening.happened(c, snapshot, day=moment or None)}
    )
    sent = {q for g in groups for kind, q in g.facts if kind == "已核"}
    if plan.entrance and not groups:
        from novel.verify.extract.materials import inputs

        sent.update(q for kind, q in inputs(c, store, snapshot, draft)[-1] if kind == "已核")
    before, terms, aliases, versions = {}, {}, {}, {}
    disclosure = []
    if snapshot.last_chapter and (cue := seam(c, store, snapshot, plan, draft)):
        before["前章末场"] = cue
        disclosure.append(
            dict(
                材料号="Z1",
                引证=["前章末场"],
                来源章=snapshot.last_chapter,
                视角=groups[0].viewpoint if groups else viewpoint,
                说明="仅依实发接缝及定稿实证，其他人的所知不得据此推定。",
            )
        )
    # No plans, requested outcomes, projected changes or inferred explanations in the first reading.
    for name, n in plan.records.items():
        r = records[n]
        mapped = []
        for q in opening.evidence(c, store, snapshot, n, versions=versions):
            prior = name.startswith("M") and (
                q in sent if groups or n in plan.entrance else n in happened
            )
            dest = before if prior else terms
            label = ("前态" if prior else "委托") + str(len(dest) + 1)
            dest[label] = q
            mapped.append(label)
        aliases[n] = tuple(mapped)
        disclosure.append(
            dict(
                材料号=name,
                引证=mapped,
                类别=r.kind,
                公开范围=r.disclosure,
                可能公开章=r.visible_at,
                身份=r.subject,
                对象=r.target,
                说者=r.speaker_name,
                感知=[
                    dict(人=k.observer, 态度=k.stance, 故事日=k.at_day)
                    for k in archive.knowledge
                    if k.record_id == n
                ],
                听者与场合=list(
                    dict.fromkeys(
                        (m.listener, m.occasion) for m in archive.mentions if m.record_id == n
                    )
                ),
            )
        )
    windows = tuple(
        dict(
            起场=g.unit.first,
            止场=g.unit.last,
            起段=g.first,
            止段=g.last,
            视角=g.viewpoint,
            时点=g.moment,
            前态=[
                k
                for k, q in before.items()
                if any(q == fact and kind in ("已核", "上章实发接缝") for kind, fact in g.facts)
            ],
        )
        for g in groups
    )
    # Reconstruct D13's branch from the actual W04 citations of each unit.
    # A fact in a different scene, a future disclosure or a plan is not evidence.
    selected = {}
    if any(plan.graph.routes.values()):
        from novel.verify.extract.materials import inputs

        def released(parts, facts):
            used = {k for scene in parts for k in scene.候选材料号}
            news = {m.来源 for scene in parts for m in scene.新消息}
            available = {q for kind, q in facts if kind == "已核"}
            received = {
                n
                for k, n in plan.records.items()
                if k in used - news and any(before.get(z) in available for z in aliases[n])
            }
            selected.update(select(plan, used, received))

        if groups:
            for group in groups:
                released(scenes[group.unit.first - 1 : group.unit.last], group.facts)
        else:
            released(scenes, inputs(c, store, snapshot, draft)[-1])
    # V02 and later invalidation notices refer to the original P07 positions.
    # The active graph has discharged old terms and may have fewer branches.
    shown = dict(selected)
    if snapshot.last_chapter and any(
        len(a.前提) != len(plan.graph.routes[i]) for i, a in enumerate(plan.proposal.actions(), 1)
    ):
        from novel.planning.chapter import continuation

        cue = continuation.read(c, store, snapshot, plan.start_receipt)
        for i, a in enumerate(plan.proposal.actions(), 1):
            if not a.前提:
                continue
            paths = cue.remaining_routes(a)
            shown[i] = paths[selected.get(i, 1) - 1][0]
    issues, checks, premises = agenda(
        aggregate,
        plan,
        view,
        records,
        aliases,
        permit,
        questions,
        assignment,
        groups,
        selected=shown,
    )
    if any(row.item.种类 == "资源" for row in aggregate.changes):
        from novel.memory import ledger

        issues = ledger.review(c, store, snapshot, aggregate, view, issues, checks, groups=groups)
    return Context(
        aggregate,
        risk(plan, records, view),
        viewpoint,
        moment,
        issues,
        checks,
        premises,
        before,
        terms,
        tuple(disclosure),
        permit.duties if permit else (),
        bool(permit),
        scale.guidance(
            scale.read_spec(c, snapshot.book_id),
            stage="审校",
            layout=plan.position.volume.book.layout,
        ),
        windows,
        tuple(sorted(selected.items())),
    )


def build(context, mode, *, reading=None):
    independent = mode == "independent"
    check(
        mode in ("independent", "compare")
        and (reading is None or not independent and type(reading) is Reading),
        "wrong_review_mode",
    )
    if not independent:
        check(not context.independent or reading is not None, "missing_first_reading")
        if reading is not None:
            from .judgment import assess

            assess(build(context, "independent"), reading)
    aggregate = context.aggregate
    draft = aggregate.candidate
    ref = RecordRef(draft.version.text.source.owner_id, "候选", draft.writer, draft.revision)
    coverage = dict(enumerate(aggregate.coverage, 1))
    blocks = []
    sources = {"本稿": {}}
    origins = {}

    def add(slot, value):
        text = value if isinstance(value, str) else canonical(value)
        blocks.append(Block(slot, text, ref, "private", moment=context.moment))

    def evidence(slot, table):
        for label, q in table.items():
            positions = "、".join(f"第{s.paragraph}段 [{s.start},{s.end})" for s in q.spans)
            add(slot, f"{label} {positions}")
            blocks.append(Block(slot, q.quote, q, "private", moment=context.moment))
            # Keep the original CR/LF bytes in the block and cite only the visible
            # extent of each physical paragraph, including any intervening blank.
            lines = re.split(r"\r\n?|\n", q.quote)
            sources[label] = {s.paragraph: line for s, line in zip(q.spans, lines, strict=True)}
            origins[label] = q

    add("模式", ("只读。" if independent else "对照。") + context.guidance + guide(mode))
    moments = {
        n: scene["时点"]
        for scene in context.scenes
        for n in range(scene["起段"], scene["止段"] + 1)
    }
    for p in draft.version.paragraphs:
        line = draft.text[p.start : p.end]
        sources["本稿"][p.number] = line
        add("原文", f"本稿第{p.number}段" + ("（空段）" if not line.strip() else ""))
        if line.strip():
            q = draft.version.excerpt(p.number, 0, p.number, len(line))
            blocks.append(
                Block("原文", q.quote, q, "draft", moment=moments.get(p.number, context.moment))
            )
    if context.scenes:
        add(
            "视角",
            dict(
                分场=context.scenes,
                说明="时点为零表示未明。按各场视角与时点读取，前态只列已证引证，角色所知须核原文。",
            ),
        )
    else:
        add("视角", dict(人物=context.viewpoint, 故事时点=context.moment or "未明"))
    if context.before:
        evidence("前态", context.before)
    else:
        add("前态", "没有已证实的开篇前态。")
    add(
        "责任目录",
        dict(
            章=draft.chapter,
            段内码点区间="含起不含止",
            责任=[dict(号=i, 段=s.paragraph, 起=s.start, 止=s.end) for i, s in coverage.items()],
        ),
    )

    issues = ()
    changes = {}
    basis = {}
    premises = {}
    if not independent:
        issues = context.issues
        changes = dict(enumerate(aggregate.changes, 1))
        basis = dict(context.basis)
        if reading:
            for concern in reading.疑点:
                n = len(basis) + 1
                basis[n] = canonical(concern.model_dump())
                issues += (
                    Issue(
                        len(issues) + 1,
                        "独读疑点",
                        "复核初读原句与疑点。",
                        (n,),
                        (),
                        tuple(coverage),
                    ),
                )
        premises = context.premises
        add(
            "必核项",
            dict(
                范围="各项按所列责任号核查，全章指责任目录全部号。",
                核验表=[
                    dict(
                        项号=i.id,
                        类别=i.kind,
                        核查=i.text,
                        责任号=i.coverage if len(i.coverage) != len(coverage) else "全章",
                        依据编号=i.basis,
                        可失效前提=i.premises,
                        变化序号=i.changes,
                        未核清=i.missing,
                    )
                    for i in issues
                ],
                依据=basis,
                前提=premises,
            ),
        )
        locked = "零" if draft.chapter == 1 else str(draft.chapter - 1)
        add("硬条件", f"已锁{locked}章。期限依用户原话判定，拟议结果与文字承诺均不能证明履行。")
        evidence("硬条件", context.terms)
        add(
            "披露",
            dict(
                材料=context.access,
                已锁披露="无"
                if draft.chapter == 1
                else "前章末场。仅可按本轮已给定稿引证核对，缺证须补查。",
                注意="允许公开不等于此前已公开。分开核人物所知与读者所见。",
            ),
        )
        add("许可", dict(终章已获准=context.terminal, 收束要求=context.duties))
        add(
            "实际变化",
            dict(
                变化=[dict(序号=i, 内容=e.item.model_dump()) for i, e in changes.items()],
                待辨=[x.item.model_dump() for x in aggregate.doubts],
                未完=[x.item.model_dump() for x in aggregate.unfinished],
            ),
        )
        if reading is not None:
            add("实际变化", dict(独读回执=reading.model_dump()))
    return Packet(
        tuple(blocks),
        mode,
        aggregate,
        coverage,
        sources,
        issues,
        basis,
        premises,
        changes,
        context.viewpoint,
        context.moment,
        origins,
    )
