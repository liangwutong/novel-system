"""Explicit I01 recovery. Preserve the original packet and every metered attempt."""

from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .materials import reading

INSTRUCTIONS = (
    "本次独立精简提取。重新通读全部责任段，不续写、不猜测先前结果。"
    "按原句顺序直接给紧凑 JSON，不输出分析、解释或示例。"
    "逐项保留独立要求、限制、事实、偏好和明确留白。同一事项的修饰语、条件与范围随本项记录，"
    "不拆成重复条目。不同事项不可合并，不漏否定、时间、知情与公开限制。"
    "除须照录的原话外用简明短语。每项仍须逐字引用整句，逐段完整覆盖，存疑照实待回查。"
)


def bindings(c, book, snapshot, last, prospective, extend=None):
    """Bind a registered child, or compile its single successor in local enrollment only."""
    entries = {}
    for row in c.execute(
        """SELECT t.*,b.batch,b.manifest,b.packet,o.result_ref AS selected,
        CASE WHEN t.revision=3 THEN json_extract(t.scope,'$.original') ELSE a.input_sha256 END AS original
        FROM extract_batches b JOIN tasks t USING(book_id,task_id)
        LEFT JOIN extract_outputs o USING(book_id,batch,task_id)
        LEFT JOIN task_calls a ON a.book_id=t.book_id AND a.task_id=t.parent AND a.attempt=1
        WHERE t.book_id=? AND t.run_id='intake' AND t.root=1 AND t.kind='extract'
        AND t.acceptance='I01' AND t.snapshot_id=? AND (t.revision>=2 OR b.batch=? OR b.batch>=?)
        ORDER BY b.batch""",
        (book, snapshot, prospective, extend),
    ):
        if not graph.valid(c, row):
            continue
        task, parent, prior = row["task_id"], row["parent"], row["original"]
        manifest = sha256(row["manifest"].encode()).hexdigest()
        if row["revision"] in (2, 3):
            entries[task] = (parent, row["batch"], prior, manifest)
        if not row["selected"] and (
            row["revision"] == 1
            and row["batch"] == prospective
            or extend
            and row["batch"] >= extend
            and row["revision"] < 3
        ):
            last += 1
            entries[last] = (task, row["batch"], row["packet"], manifest)
    return entries


def active(service):
    return service.db.read(
        lambda c: tuple(
            r[0]
            for r in c.execute(
                """SELECT b.batch FROM extract_batches b JOIN tasks t USING(book_id,task_id)
        LEFT JOIN extract_outputs o USING(book_id,batch,task_id)
        WHERE t.book_id=? AND t.revision=3 AND o.result_ref IS NULL ORDER BY b.batch""",
                (service.book,),
            )
        )
    )


def extend(owner, batch):
    """Resume an interrupted local conversion. Never send a mixed pending queue."""
    pending = owner.pending()
    check(pending and pending[0] == batch, "wrong_recovery_batch")
    plan = []
    for n in pending:
        row = owner._batch(n)
        latest = owner.service.latest(row["task_id"])
        if row["revision"] == 3:
            check(not latest, "reread_exhausted")
            continue
        if n == batch:
            check(row["revision"] == 2 and latest and latest.attempt == 1, "wrong_recovery_batch")
        else:
            check(row["revision"] == 1 and latest is None, "already_dispatched")
        plan.append(row)
    for row in plan:
        enroll(owner, row, extended=True)


def enroll(owner, row, *, extended=False):
    book, db = owner.book, owner.db
    task, batch, expected = row["task_id"], row["batch"], row["packet"]
    check(not row["result_ref"], "extraction_finished")
    if row["parent"] != 1 and not extended:
        check(row["revision"] == 2, "wrong_recovery_batch")
        check(not owner.service.latest(task), "reread_exhausted")
        return task
    original, rows, owned = owner._restore(row)
    head = original.request.expected
    if extended:
        if row["revision"] == 2:
            owner.gateway.finish_length(original, expected, owner._claim)
            receipts = [(expected, "complete")]
        else:
            check(owner.gateway.prepare(original).frozen.fingerprint == expected, "request_changed")
            receipts = []
    else:
        owner.gateway.finish_resolution_pair(original, expected, owner._claim)
        receipts = [(expected, "complete"), (owner.service.latest(task).input_sha256, "complete")]
    child = db.read(
        lambda c: c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)).fetchone()[
            0
        ]
    )
    job, _ = owner._job(
        head,
        rows,
        batch,
        child,
        owned,
        parent=task,
        original=expected,
        extended=extended,
        reading=reading(row["manifest"]),
    )
    packet = owner.gateway.prepare(job).frozen.fingerprint

    def resume(c):
        current = graph.current(c, book, task)
        if current["state"] == "blocked":
            check(current["reason"] == "truncated", "wrong_recovery")
            graph.resume(c, book, task, "rebuild")

    db.write(resume)

    def write(c, current):
        calls = c.execute(
            "SELECT input_sha256,state FROM task_calls WHERE book_id=? AND task_id=? ORDER BY attempt",
            (book, task),
        )
        check(
            [tuple(r) for r in calls] == receipts,
            "changed_attempt",
        )
        node = graph.Task(
            child,
            "extract",
            head.snapshot_id,
            canonical({"batch": batch, "original": expected}) if extended else f"重读批{batch}",
            "I01",
            parent=task,
            revision=3 if extended else 2,
            depends=("commission", "instruction"),
        )
        graph.add(c, book, "intake", (node,))
        moved = c.execute(
            """UPDATE extract_batches SET task_id=?,packet=?
            WHERE book_id=? AND batch=? AND task_id=? AND packet=? AND manifest=?
            AND NOT EXISTS(SELECT 1 FROM extract_outputs WHERE book_id=? AND batch=?)""",
            (child, packet, book, batch, task, expected, row["manifest"], book, batch),
        )
        check(moved.rowcount == 1, "extraction_finished")
        return Change(
            current,
            (RecordRef(book, "委托重读", batch, 2 if extended else 1),),
            successors=(child,),
        )

    request = Request(
        book,
        "intake",
        task,
        f"委托重读{batch}",
        head,
        {"original": expected, "packet": packet},
        parent=row["parent"],
    )
    owner.gateway.committer.apply(
        "extract_extend" if extended else "extract_reanalyze",
        request,
        guard=owner.service.guard(owner._claim(task), request),
        write=write,
    )
    return child


def collect(owner):
    """A crash after the child's business commit must not leave the root waiting."""
    book = owner.book
    rows = owner.db.read(
        lambda c: c.execute(
            """SELECT t.parent,p.parent,b.batch,
            CASE WHEN t.revision=3 THEN json_extract(t.scope,'$.original')
                 ELSE a.input_sha256 END,o.result_ref
        FROM extract_batches b JOIN extract_outputs o USING(book_id,batch,task_id)
        JOIN tasks t USING(book_id,task_id)
        JOIN tasks p ON p.book_id=t.book_id AND p.task_id=t.parent
        LEFT JOIN task_calls a ON a.book_id=p.book_id AND a.task_id=p.task_id AND a.attempt=1
        WHERE b.book_id=? AND t.revision IN (2,3) AND t.state='done' AND t.result_ref=o.result_ref
        AND (p.state IN ('ready','running') OR (p.revision=2 AND EXISTS(
            SELECT 1 FROM tasks g WHERE g.book_id=p.book_id AND g.task_id=p.parent AND g.state!='done')))""",
            (book,),
        ).fetchall()
    )
    for task, parent, batch, original, ref in rows:
        summary = _finish(owner, task, batch, parent, original, ref)
        if parent != 1:
            first = owner.service.attempt(parent, 1)
            _finish(owner, parent, batch, 1, first.input_sha256, summary)


def _finish(owner, task, batch, parent, original, ref):
    book = owner.book
    summary = fingerprint((original, ref))
    row = owner.db.read(lambda c: graph.current(c, book, task))
    if row["state"] == "done":
        check(row["result_ref"] == summary, "wrong_result")
        return summary

    def finish(c, current):
        graph.report(c, book, task, summary)
        graph.approve(c, book, task)
        return Change(current, (RecordRef(book, "委托重读汇总", batch, row["revision"]),))

    request = Request(
        book,
        "intake",
        task,
        f"委托重读汇总{batch}",
        owner.gateway.committer.current(),
        {"summary": summary},
        parent=parent,
    )
    owner.gateway.committer.apply(
        "extract_collect" if parent == 1 else "extract_extended_collect",
        request,
        guard=owner.service.guard(owner._claim(task), request),
        write=finish,
    )
    return summary
