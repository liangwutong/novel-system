"""Explicit two-level I02 recovery. Preserve every original packet, attempt and reservation."""

from hashlib import sha256

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .materials import OUTLINE_LAYOUT, read
from .results import _parts

_REPLACEMENTS = {1: 2, 5: 6}


def _digest(data):
    return sha256(canonical(data).encode()).hexdigest()


def subdivide(owner, part, *, recompose=False):
    check(type(part) is int and part > 0, "unknown_part")
    book, db = owner.book, owner.db
    children = db.read(
        lambda c: tuple(
            r[0]
            for r in c.execute(
                """SELECT b.part FROM resolve_batches p JOIN tasks t ON t.book_id=p.book_id AND t.parent=p.task_id
        JOIN resolve_batches b ON b.book_id=t.book_id AND b.task_id=t.task_id
        WHERE p.book_id=? AND p.part=? ORDER BY b.part""",
                (book, part),
            )
        )
    )
    if children:
        check((len(children) == 1) == recompose, "wrong_recovery")
        return children
    job, expected, inputs = owner._load(part)
    task, head = job.request.task_id, job.request.expected
    parent = job.request.parent
    revision = db.read(lambda c: graph.current(c, book, task)["revision"])
    if recompose:
        # Replace the layout once without changing the connected component.
        check(revision in _REPLACEMENTS and owner.layout >= _REPLACEMENTS[revision], "wrong_layout")
        revision = _REPLACEMENTS[revision]
    elif parent != 1:
        # A formerly subdivided batch can be refined once. Never split a grandchild.
        upper = db.read(lambda c: graph.current(c, book, parent))
        check(
            upper["parent"] == 1 and upper["kind"] == "resolve" and upper["acceptance"] == "I02",
            "nested_subdivision",
        )
    ids = set(job.request.payload["aliases"])
    check(owner.gateway.prepare(job).frozen.fingerprint == expected, "request_changed")
    offset = db.read(
        lambda c: c.execute(
            "SELECT max(part) FROM resolve_batches WHERE book_id=?", (book,)
        ).fetchone()[0]
    )
    plan = owner._batches(head, inputs, ids, offset=offset, parent=task, revision=revision)
    prior = owner.service.latest(task)
    # A small group can fit the token window yet invite unsupported same-name
    # merges. Only an explicit subdivision may separate its independent claims.
    names = [inputs.candidates[n].item.原称与内容.原称 for n in ids]
    isolate = (
        not recompose
        and len(plan) == 1
        and (
            revision == OUTLINE_LAYOUT
            and inputs.whole(ids)
            or revision in (6, OUTLINE_LAYOUT)
            and any(name != "未说明" and names.count(name) > 1 for name in names)
        )
    )
    if isolate:
        plan = owner._batches(
            head, inputs, ids, offset=offset, parent=task, revision=revision, isolate=True
        )
    check(len(plan) == 1 if recompose else len(plan) > 1, "unsplittable_batch")
    if prior:
        # The gateway rechecks the two receipts and their exact charges.
        failure = owner.gateway.finish_resolution_pair(
            job, expected, owner._claim, recompose=recompose, isolate=isolate
        )

        def resume(c):
            row = graph.current(c, book, task)
            if row["state"] == "blocked":
                check(
                    row["reason"] == failure,
                    "wrong_recovery",
                )
                graph.resume(c, book, task, "rebuild")

        db.write(resume)

    def enroll(c, current):
        calls = c.execute(
            "SELECT input_sha256, state FROM task_calls WHERE book_id=? AND task_id=? ORDER BY attempt",
            (book, task),
        )
        check(
            [tuple(row) for row in calls]
            == ([(expected, "complete"), (prior.input_sha256, "complete")] if prior else []),
            "changed_attempt",
        )
        tasks = owner._enroll(c, current, plan, task, revision=revision)
        for child, _, _, members in plan:
            moved = c.executemany(
                "UPDATE resolve_candidates SET part=? WHERE book_id=? AND part=? AND candidate=?",
                ((child, book, part, n) for n in members),
            )
            check(moved.rowcount == len(members), "changed_candidates")
        return Change(current, (RecordRef(book, "归并细分", part, 1),), successors=tasks)

    req = Request(
        book,
        "intake",
        task,
        f"归并细分_{part}",
        head,
        {"original": expected, "plan": _digest(plan)},
        parent=parent,
    )
    lease = owner._claim(task)
    owner.gateway.committer.apply(
        "resolve_subdivide", req, guard=owner.service.guard(lease, req), write=enroll
    )
    return tuple(child for child, _, _, _ in plan)


def _selected(c, book, task):
    rows = _parts(c, book, parent=task)
    check(rows, "incomplete_resolution")
    if len(rows) == 1:
        child = c.execute(
            """SELECT t.revision FROM tasks t JOIN resolve_batches b USING(book_id,task_id)
        WHERE b.book_id=? AND b.part=? AND t.parent=?""",
            (book, rows[0][0], task),
        ).fetchone()
        check(
            child and child[0] == _REPLACEMENTS.get(graph.current(c, book, task)["revision"]),
            "incomplete_resolution",
        )
    # The leaves alone own the immutable I01 alias numbers, also for nested groups.
    ids = tuple(
        sorted(
            n
            for row in rows
            for (n,) in c.execute(
                "SELECT candidate FROM resolve_candidates WHERE book_id=? AND part=?",
                (book, row[0]),
            )
        )
    )
    return ids, tuple((row[0], row[2]) for row in rows)


def collect(owner):
    # A resumed coordinator closes only after every child has a selected business receipt.
    # Closing an inner group may make its own parent ready in the same restart.
    # Two levels of actual division and at most one layout replacement.
    for _ in range(3):
        parents = owner.db.read(
            lambda c: c.execute(
                """SELECT b.part,b.task_id,b.packet,t.parent,t.revision
                FROM resolve_batches b JOIN tasks t USING(book_id,task_id)
                WHERE b.book_id=? AND t.state IN ('ready','running')
                AND EXISTS(SELECT 1 FROM tasks x WHERE x.book_id=b.book_id
                    AND x.parent=b.task_id AND x.kind='resolve') ORDER BY b.part""",
                (owner.book,),
            ).fetchall()
        )
        if not parents:
            break
        for part, task, packet, parent, revision in parents:
            _finish(owner, part, task, packet, parent, revision)


def _finish(owner, part, task, packet, parent, revision):
    book = owner.book
    head = owner.gateway.committer.current()
    inputs, selected = owner.db.read(
        lambda c: (read(c, book, owner.store), _selected(c, book, task))
    )
    ids, refs = selected
    original = owner._job(head, inputs, part, task, ids, parent=parent, revision=revision)
    check(owner.gateway.prepare(original).frozen.fingerprint == packet, "incomplete_resolution")
    summary = _digest((packet, refs))

    def close(c, current):
        check(_selected(c, book, task) == selected, "changed_candidates")
        graph.report(c, book, task, summary)
        graph.approve(c, book, task)
        return Change(current, (RecordRef(book, "归并汇总", part, 1),))

    req = Request(
        book, "intake", task, f"归并汇总_{part}", head, {"summary": summary}, parent=parent
    )
    owner.gateway.committer.apply(
        "resolve_collect", req, guard=owner.service.guard(owner._claim(task), req), write=close
    )
