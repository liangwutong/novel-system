"""Reopen a length-stopped first reading only after the same commission was rechecked."""

import json

from novel.core.material.model import check
from novel.workflow import graph

from .materials import read


def binding(c, book, snapshot, last):
    row = c.execute(
        """SELECT t.*,s.scope AS reading,s.packet FROM intent_steps s JOIN tasks t USING(book_id,task_id)
           WHERE s.book_id=? AND s.step=1 AND s.mode='main' AND t.snapshot_id=? AND t.kind='intent'
           AND NOT EXISTS(SELECT 1 FROM intent_outputs o WHERE o.book_id=s.book_id)""",
        (book, snapshot),
    ).fetchone()
    if not row or not graph.valid(c, row):
        return None
    scope = json.loads(row["reading"])
    if scope.get("compact") and scope["review_parent"] == row["parent"]:
        return row["parent"], row["task_id"], scope["prior_packet"], scope["basis"]
    if row["parent"] != 1 or not scope.get("brief"):
        return None
    stops = c.execute(
        """SELECT count(*) FROM dispatch_replies WHERE book_id=? AND task_id=?
           AND attempt IN (1,2) AND status='truncated'""",
        (book, row["task_id"]),
    ).fetchone()[0]
    if stops == 2:
        return row["task_id"], last + 1, row["packet"], None
    return None


def belongs(binding, req, who, *, before_intent=False):
    if req.payload.get("semantic") is True:
        return (
            (
                req.parent == 1
                and before_intent
                or bool(binding and req.parent == binding[0] and binding[3] is None)
            )
            and who.role == "I03"
            and req.request_id == f"verify_{req.task_id}"
            and req.payload.get("mode") in ("independent", "compare")
        )
    return (
        binding is not None
        and req.parent == binding[0]
        and who.role == "I04"
        and req.task_id == binding[1]
        and req.request_id == f"intent_{req.task_id}"
        and req.payload.get("mode") == "main"
        and req.payload.get("prior_packet") == binding[2]
        and (binding[3] is None or req.payload.get("basis") == binding[3])
    )


def _restore(owner, record):
    book, task = owner.book, record["task_id"]
    scope = json.loads(record["scope"])
    head = owner.gateway.committer.current()
    check(
        not head.memory
        and not record["result_ref"]
        and owner.pending() == (1,)
        and scope.get("brief")
        and scope["mode"] == "main"
        and "review_parent" not in scope,
        "wrong_recovery",
    )

    def prior(c):
        row = graph.current(c, book, task)
        check(
            row["parent"] == 1
            and row["snapshot_id"] == head.snapshot_id
            and row["kind"] == "intent"
            and graph.valid(c, row),
            "wrong_recovery",
        )
        first = c.execute(
            """SELECT min(s.step) FROM verify_steps s JOIN tasks t USING(book_id,task_id)
               WHERE s.book_id=? AND t.parent=? AND json_extract(s.scope,'$.semantic')=1""",
            (book, task),
        ).fetchone()[0]
        inputs = read(c, book, owner.store, owner.allow, through_step=first - 1 if first else None)
        check(
            scope["basis"] == inputs.basis and list(inputs.rows) == scope["paragraphs"],
            "intent_basis_changed",
        )
        return inputs

    old = owner.db.read(prior)
    job = owner._job(task, head, scope, old, ())
    return job, scope


def prepare(owner):
    record = owner._lookup(1)
    original, _ = _restore(owner, record)
    task = original.request.task_id
    owner.gateway.finish_resolution_pair(original, record["packet"], owner._claim)

    def resume(c):
        row = graph.current(c, owner.book, task)
        if row["state"] == "blocked":
            check(row["reason"] == "truncated", "wrong_recovery")
            graph.resume(c, owner.book, task, "rebuild")
        check(graph.current(c, owner.book, task)["state"] == "ready", "wrong_recovery")

    owner.db.write(resume)
    return task


def recover(owner):
    from novel.book.reindex import reindex

    record = owner._lookup(1)
    if json.loads(record["scope"]).get("compact"):
        return 1
    original, scope = _restore(owner, record)
    inputs = owner._inputs()
    check(inputs.basis != scope["basis"], "intent_basis_changed")
    reindex(owner, 1, original, record["packet"], scope, inputs, (), compact=True)
    return 1
