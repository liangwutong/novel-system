"""Immutable deltas over accepted plans. The snapshot selects the prefix of receipts."""

import json
from dataclasses import astuple, replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.planning.actions import Action
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph


def next_id(c, b):
    return c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]


def request(case, draft, n):
    return Request(
        case.snapshot.book_id,
        "planning",
        n,
        f"换案采纳{n}",
        case.snapshot,
        dict(
            scope=case.key,
            lock=case.lock,
            basis=draft.basis,
            answer=fingerprint(draft.answer.model_dump()),
        ),
    )


def output(b, plan, scope, n, raw, task):
    return RecordRef(b, "换案_" + fingerprint([scope, raw, task]), n, plan)


def _rows(c, s, *, current=False):
    extra = (
        "AND s.last_chapter=? AND s.memory=? ORDER BY s.plan DESC LIMIT 1"
        if current
        else "ORDER BY s.plan"
    )
    args = (s.book_id, s.commission, s.plan)
    if current:
        args += (s.last_chapter, s.memory)
    for r in c.execute(
        f"""SELECT s.plan,r.task_id,r.outputs,r.actual,p.scope,p.proof,x.task_id AS root
        FROM receipts r JOIN book_snapshots s ON s.book_id=r.book_id AND s.snapshot_id=r.actual
        LEFT JOIN plan_switches p ON p.book_id=r.book_id AND p.plan=s.plan AND p.request_id=r.request_id
        LEFT JOIN successors x ON x.book_id=r.book_id AND x.receipt_id=r.receipt_id AND x.position=0
        WHERE r.operation='replan' AND r.book_id=? AND s.commission=? AND s.plan<=? {extra}""",
        args,
    ):
        expected = output(s.book_id, r["plan"], r["scope"], r["task_id"], r["proof"], r["root"])
        check(
            r["proof"] and r["root"] and json.loads(r["outputs"]) == [list(astuple(expected))],
            "changed_switch",
        )
        yield r


def latest(c, s):
    row = next(_rows(c, s, current=True), None)
    if row:
        return row["root"], row["actual"]


def overlay(c, s, p, g):
    for row in _rows(c, s):
        edits = {
            (v, i): Action.model_validate(value) if value else None
            for v, i, value in json.loads(row["proof"])["changes"]
            if v == g.version
        }
        if edits:
            from .patch import apply

            p, g = apply(p, g, edits)
    return p, g


def publish(c, current, case, draft, req, proof):
    b, n = current.book_id, req.task_id
    old = graph.current(c, b, case.root)
    check(old["state"] in ("ready", "blocked") and graph.valid(c, old), "inactive_replan")
    graph.report(c, b, n, req.fingerprint)
    graph.approve(c, b, n)
    selected = c.execute(
        """SELECT task_id FROM replan_turns WHERE book_id=? AND scope=?
        UNION ALL SELECT task_id FROM switch_reviews WHERE book_id=? AND scope=?""",
        (b, case.key, b, case.key),
    )
    graph.seal(c, b, (n, *(r[0] for r in selected)))
    c.execute(
        "UPDATE tasks SET state='stale',reason='basis_changed' WHERE book_id=? AND task_id=?",
        (b, case.root),
    )
    after = replace(current, plan=current.plan + 1, snapshot_id=f"换案{n}")
    task = next_id(c, b)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                task,
                "check",
                after.snapshot_id,
                "锁后影响分析",
                "impact",
                chapter=current.last_chapter,
            ),
        ),
    )
    changes = [
        [v, i, value.model_dump() if value else None] for (v, i), value in draft.changes.items()
    ]
    raw = canonical(dict(proof, changes=changes))
    c.execute(
        "INSERT INTO plan_switches(book_id,plan,scope,request_id,proof) VALUES(?,?,?,?,?)",
        (b, after.plan, case.key, req.request_id, raw),
    )
    return Change(after, (output(b, after.plan, case.key, n, raw, task),), successors=(task,))
