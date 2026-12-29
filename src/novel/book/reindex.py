"""Replace an exhausted quote transcription with one bounded, indexed review."""

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint as digest
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph


def reindex(owner, step, original, expected, scope, inputs, turns, *, compact=False):
    book = owner.book
    parent = original.request.task_id
    head = original.request.expected
    planning = original.request.run_id == "planning"
    if compact:
        check(
            not planning
            and step == 1
            and not turns
            and scope["mode"] == "main"
            and "review_parent" not in scope
            and scope["basis"] != inputs.basis,
            "wrong_recovery",
        )
    owner.gateway.finish_resolution_pair(original, expected, owner._claim, recompose=not compact)
    child = (
        owner.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)
            ).fetchone()[0]
        )
        if planning
        else owner._task()
    )
    if compact:
        active = dict(
            scope,
            review_parent=parent,
            prior_packet=expected,
            prior_scope=scope,
            compact=True,
            basis=inputs.basis,
        )
    else:
        active = dict(scope, review_parent=parent, prior_packet=expected, indexed=True)
    if planning:
        job = owner._job(child, active, inputs, turns)
        node = graph.Task(child, "plan", head.snapshot_id, f"前提核对{step}", "book", parent=parent)
    else:
        job = owner._job(child, head, active, inputs, turns)
        node = graph.Task(
            child,
            "intent",
            head.snapshot_id,
            "复核后重读意图" if compact else f"解释依据核验{step}",
            "main" if compact else "compare",
            parent=parent,
            depends=("commission", "instruction"),
        )
    packet = owner.gateway.prepare(job).frozen.fingerprint

    def resume(c):
        row = graph.current(c, book, parent)
        if row["state"] == "blocked":
            check(not compact and row["reason"] == "schema_error", "wrong_recovery")
            graph.resume(c, book, parent, "rebuild")

    owner.db.write(resume)

    def enroll(c, current):
        if compact:
            from novel.book import verify

            confirmed = verify.results(c, book)
            check(
                confirmed.publishable and digest(confirmed.receipts) == inputs.basis,
                "intent_basis_changed",
            )
        graph.add(c, book, original.request.run_id, (node,))
        if planning:
            sql = """UPDATE book_plan_steps SET task_id=?,scope=?,packet=?
                WHERE book_id=? AND step=? AND task_id=? AND packet=?
                AND NOT EXISTS(SELECT 1 FROM book_plan_outputs WHERE book_id=? AND step=?)"""
        else:
            sql = """UPDATE intent_steps SET task_id=?, scope=?, packet=?
                WHERE book_id=? AND step=? AND task_id=? AND packet=? AND mode=?
                AND NOT EXISTS(SELECT 1 FROM intent_outputs WHERE book_id=? AND step=?)"""
        moved = c.execute(
            sql,
            (
                child,
                canonical(active),
                packet,
                book,
                step,
                parent,
                expected,
                *(() if planning else (active["mode"],)),
                book,
                step,
            ),
        )
        check(moved.rowcount == 1, "plan_finished" if planning else "intent_finished")
        return Change(
            current,
            (RecordRef(book, "全书轮" if planning else "意图轮", step, 2),),
            successors=(child,),
        )

    req = Request(
        book,
        original.request.run_id,
        parent,
        f"前提分派{step}" if planning else f"解释依据分派{step}",
        head,
        {"original": expected, "packet": packet},
        parent=original.request.parent,
    )
    owner.gateway.committer.apply(
        "book_index" if planning else "intent_index",
        req,
        guard=owner.service.guard(owner._claim(parent), req),
        write=enroll,
    )


def collect(owner, turn, *, root=None):
    planning = root is not None
    receipt = turn.ref if planning else turn.receipt
    book = owner.book
    task = turn.scope["review_parent"]
    summary = digest((turn.scope["prior_packet"], receipt))
    row = owner.db.read(lambda c: graph.current(c, book, task))
    if row["state"] == "done":
        check(row["result_ref"] == summary, "wrong_result")
        return

    label = "前提复核汇总" if planning else "解释复核汇总"

    def finish(c, current):
        check(
            c.execute(
                """SELECT 1 FROM tasks
           WHERE book_id=? AND parent=? AND state='done' AND result_ref=?""",
                (book, task, receipt),
            ).fetchone(),
            "incomplete_review" if planning else "incomplete_intent",
        )
        graph.report(c, book, task, summary)
        graph.approve(c, book, task)
        return Change(current, (RecordRef(book, label, task, 1),))

    req = Request(
        book,
        "planning" if planning else "intake",
        task,
        f"{label}{task}",
        owner.gateway.committer.current(),
        {"summary": summary},
        parent=root if planning else 1,
    )
    owner.gateway.committer.apply(
        "book_collect" if planning else "intent_collect",
        req,
        guard=owner.service.guard(owner._claim(task), req),
        write=finish,
    )
