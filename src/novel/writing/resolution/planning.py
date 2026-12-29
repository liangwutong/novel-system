"""Return one unpublished W04 to the chapter planner, preserving the W03 disclosure."""

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.planning import chapter, ending
from novel.planning.volume.ledger import boundary_request, dispatch
from novel.storage.commit import Change
from novel.workflow import graph


def _source(c, work):
    row = work._row(c)
    check(row and row["status"] == "recheck" and work._live(c, row), "writing_revoked")
    s = work.req.expected
    plan = chapter.results(c, s)
    req, info = boundary_request(c, s, plan.position.task, row["decision_id"])
    check(
        info["writer"] == work.req.payload["writer"] and req.task_id == plan.task, "wrong_boundary"
    )
    return req, plan


def _existing(c, work):
    row = c.execute(
        """SELECT z.root,r.input_sha256,a.version FROM chapter_boundaries z
        JOIN writing_decisions d USING(book_id,decision_id)
        JOIN receipts r ON r.book_id=z.book_id AND r.operation=z.operation AND r.request_id=z.request_id
        JOIN successors s ON s.book_id=r.book_id AND s.receipt_id=r.receipt_id AND s.position=0 AND s.task_id=z.root
        LEFT JOIN chapter_plan_adoptions a ON a.book_id=z.book_id AND a.parent=z.root
        WHERE z.book_id=? AND d.request_id=? AND r.actual=?""",
        (*work.ids, work.req.expected.snapshot_id),
    ).fetchone()
    if row:
        check(row["root"] == dispatch(c, work.req.book_id), "superseded_boundary")
        if row["version"] is None:
            req, _ = _source(c, work)
            check(req.fingerprint == row["input_sha256"], "changed_boundary")
        return row["root"]


def open_plan(work, worker):
    """Create or recover the signed transition. A closing chapter needs a fresh F03."""
    check(worker.service is work.gateway.service and work.receipt(), "wrong_handoff")
    existing = worker.db.read(lambda c: _existing(c, work))
    if existing:
        return existing
    req, _ = worker.db.read(lambda c: _source(c, work))
    b = worker.book

    def write(c, current):
        actual, plan = _source(c, work)
        check(actual == req and dispatch(c, b) == plan.position.task, "changed_boundary")
        writer = work.req.payload["writer"]
        target = graph.current(c, b, writer)
        check(
            target["acceptance"] == "W04"
            and target["state"] == "blocked"
            and target["reason"] == "writing_questions"
            and not c.execute(
                "SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?", (b, writer)
            ).fetchone(),
            "writer_already_used",
        )
        graph.skip(c, b, writer, "empty")
        c.execute(
            "UPDATE send_reviews SET revoked=1 WHERE book_id=? AND target_task=?", (b, writer)
        )
        graph.report(c, b, plan.task, req.fingerprint)
        graph.approve(c, b, plan.task)
        if plan.permit:
            ending.revoke(c, current, plan.permit)
        root = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        acceptance = "F03" if plan.position.ending else "P07"
        graph.add(
            c,
            b,
            req.run_id,
            (
                graph.Task(
                    root, "plan", current.snapshot_id, "章定界", acceptance, chapter=plan.chapter
                ),
            ),
        )
        c.execute(
            """INSERT INTO chapter_boundaries
             (book_id,chapter,original,decision_id,root,request_id) VALUES(?,?,?,?,?,?)""",
            (b, plan.chapter, plan.position.task, req.payload["decision"], root, req.request_id),
        )
        return Change(current, (RecordRef(b, "章定界", root, 1),), successors=(root,))

    guard = worker.service.guard(worker._claim(req.task_id), req)
    return worker.gateway.committer.apply(
        "chapter_boundary", req, guard=guard, write=write
    ).successors[0]


def replan(work, worker):
    """Resume a pending P07/P02 and use ordinary D12 comparison and approval."""
    root = open_plan(work, worker)
    while True:
        check(worker.db.read(lambda c: _existing(c, work)) == root, "wrong_handoff")
        pending = worker.schedule()
        if not pending:
            return worker.adopt()
        worker.execute(pending[0])
