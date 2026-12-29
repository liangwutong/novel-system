"""Allow one fresh planning root for a repeated, unresolved hard requirement."""

import json

from novel.core.material import RecordRef, Request, Versions
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.planning import chapter, ending
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import assembly, patch, writer
from .allowance import check_budget


def _evidence(c, run):
    draft = run.candidate
    decision = run._bound(c)
    plan = chapter.results(c, run.snapshot)
    check(plan.task == draft.parent and decision.status == "revision", "no_hard_conflict")
    rows = c.execute(
        """SELECT turn,prior,review,targets,patch,writer,outcome FROM candidate_repairs
            WHERE book_id=? AND chapter=? ORDER BY turn""",
        (run.book, draft.chapter),
    ).fetchall()
    check(
        len(rows) == 2 and all(r["outcome"] in ("replaced", "unchanged") for r in rows),
        "repairs_incomplete",
    )
    # Both physical replies must have a matching receipt. A refusal is not new proof of success.
    assembly.previous(c, run.book, draft.chapter, 3, run.snapshot, draft.branch)
    remaining = (
        set(decision.hard_targets)
        if isinstance(decision, patch.TerminalRepair)
        else {target for _, target in decision.hard_targets}
    )
    expected = draft.writer
    for row in reversed(rows):
        check(
            (row["writer"] if row["outcome"] == "replaced" else row["prior"]) == expected,
            "wrong_repair_chain",
        )
        expected = row["prior"]
        remaining.intersection_update(json.loads(row["targets"]))
    check(remaining, "different_conflicts")
    key = fingerprint(
        [
            plan.receipt,
            plan.start_receipt,
            plan.version,
            plan.permit,
            [tuple(row) for row in rows],
            decision.receipt,
            decision.digest,
            run.report.digest,
        ]
    )
    return plan, tuple(sorted(remaining)), key


def rebuild(run, chapter_remaining_fen):
    b, draft, s = run.book, run.candidate, run.snapshot
    db = run.db
    name = f"章重编{draft.chapter}"

    def previous(c):
        row = c.execute(
            """SELECT h.root,h.prior,r.input_sha256,r.task_id,h.evidence,h.targets,r.expected,
                   d.original_calls,z.task_id AS successor FROM chapter_rebuilds h
            JOIN rebuild_disclosures d USING(book_id,chapter)
            JOIN receipts r ON r.book_id=h.book_id AND r.operation='rebuild_chapter' AND r.request_id=?
            LEFT JOIN successors z ON z.book_id=r.book_id AND z.receipt_id=r.receipt_id AND z.position=0
            WHERE h.book_id=? AND h.chapter=?""",
            (name, b, draft.chapter),
        ).fetchone()
        if row:
            check(
                row["root"] == row["successor"]
                and row["prior"] == draft.writer
                and row["expected"] == s.snapshot_id
                and request(
                    row["task_id"], row["evidence"], row["original_calls"], row["targets"]
                ).fingerprint
                == row["input_sha256"],
                "already_rebuilt",
            )
            return row["root"]

    def request(task, key, calls, responsibility):
        return _request(
            s,
            draft.chapter,
            task,
            draft.writer,
            draft.branch,
            key,
            run.report.digest,
            calls,
            responsibility,
        )

    issued = db.read(previous)
    if issued:
        return issued
    _, _, original = run._basis()
    plan, targets, key = db.read(lambda c: _evidence(c, run))
    check_budget(run.release, chapter_remaining_fen, closing=plan.position.ending)

    def allocate(c):
        scope = "重编" + key
        prior = c.execute(
            "SELECT task_id FROM tasks WHERE book_id=? AND scope=? AND acceptance='rebuild'",
            (b, scope),
        ).fetchone()
        if prior:
            return prior[0]
        check(graph.head(c, b) == s, "changed_book")
        n = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        graph.add(
            c,
            b,
            "planning",
            (graph.Task(n, "check", s.snapshot_id, scope, "rebuild", chapter=draft.chapter),),
        )
        return n

    task = db.write(allocate)
    calls = canonical(
        [(block.reason, block.text) for block in writer.history(run.release, original, draft)]
    )
    req = request(task, key, calls, canonical(targets))

    def record(c, current):
        live, open_targets, digest = _evidence(c, run)
        check(digest == key and open_targets == targets, "changed_rebuild")
        if live.permit:
            ending.revoke(c, current, live.permit)
        root = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
        role = "F03" if live.position.ending else "P07"
        graph.report(c, b, task, key)
        graph.approve(c, b, task)
        graph.add(
            c,
            b,
            "planning",
            (
                graph.Task(
                    root,
                    "plan",
                    s.snapshot_id,
                    f"重编第{draft.chapter}章",
                    role,
                    chapter=draft.chapter,
                ),
            ),
        )
        c.execute(
            """INSERT INTO chapter_rebuilds(book_id,chapter,original,prior,root,targets,evidence)
                     VALUES(?,?,?,?,?,?,?)""",
            (b, draft.chapter, live.position.task, draft.writer, root, canonical(targets), key),
        )
        c.execute(
            "INSERT INTO rebuild_disclosures VALUES(?,?,?,?)",
            (b, draft.chapter, run.report.digest, calls),
        )
        return Change(current, (RecordRef(b, "章重编", root, 1),), successors=(root,))

    lease = run._claim(task)
    run.release.gateway.committer.apply(
        "rebuild_chapter", req, guard=run.release.service.guard(lease, req), write=record
    )
    return db.read(previous)


def _request(s, number, task, prior, branch, evidence, comparison, original, targets):
    return Request(
        s.book_id,
        "planning",
        task,
        f"章重编{number}",
        s,
        dict(
            writer=prior,
            evidence=evidence,
            comparison=comparison,
            history=fingerprint(original),
            targets=targets,
        ),
        branch=branch,
    )


def rebuild_history(c, snapshot):
    """Read only the adopted replacement's own chapter. Pass the result to Release(history=...)."""
    plan = chapter.results(c, snapshot)
    if plan.branch != "rebuild":
        return ()
    b, number = snapshot.book_id, plan.chapter
    row = c.execute(
        """SELECT r.prior,r.evidence,r.targets,d.comparison,d.original_calls,h.branch,h.snapshot_id,
                  u.task_id,u.input_sha256
           FROM chapter_rebuilds r JOIN rebuild_disclosures d USING(book_id,chapter)
           JOIN candidate_handoffs h ON h.book_id=r.book_id AND h.writer=r.prior
           JOIN receipts u ON u.book_id=r.book_id AND u.operation='rebuild_chapter'
                AND u.expected=h.snapshot_id AND u.request_id=?
           JOIN successors z ON z.book_id=u.book_id AND z.receipt_id=u.receipt_id AND z.position=0 AND z.task_id=r.root
           WHERE r.book_id=? AND r.chapter=? AND r.root=?""",
        (f"章重编{number}", b, number, plan.position.task),
    ).fetchone()
    check(row and graph.head(c, b) == snapshot, "missing_rebuild_history")
    prior = Versions(
        **c.execute(
            "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?",
            (b, row["snapshot_id"]),
        ).fetchone()
    )
    req = _request(
        prior,
        number,
        row["task_id"],
        row["prior"],
        row["branch"],
        row["evidence"],
        row["comparison"],
        row["original_calls"],
        row["targets"],
    )
    check(req.fingerprint == row["input_sha256"], "changed_rebuild_history")
    original = tuple(
        Block(
            "既发材料",
            message,
            RecordRef(b, "重编前实发", row["prior"], i),
            scope="private",
            reason=packet,
        )
        for i, (packet, message) in enumerate(json.loads(row["original_calls"]), 1)
    )
    return original + assembly.previous(c, b, number, 3, prior, row["branch"])
