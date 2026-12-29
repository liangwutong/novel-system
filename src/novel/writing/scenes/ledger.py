"""H16. Only the current prefix of one chapter branch may supply the next scene."""

import json

from novel.core.material import Domain, RecordRef, Source
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.storage.sqlite import sources
from novel.workflow import graph
from novel.writing.draft import handoff

from .model import Segment


def units(c, book, root):
    return c.execute(
        "SELECT * FROM scene_units WHERE book_id=? AND root=? AND active=1 ORDER BY first_scene",
        (book, root),
    ).fetchall()


def segment(row, prior):
    return Segment(
        row["root"],
        row["parent"],
        row["first_scene"],
        row["last_scene"],
        row["epoch"],
        row["chain"],
        row["minimum"],
        row["maximum"],
        tuple(prior),
    )


def current(c, snapshot, s, *, store=None):
    b = snapshot.book_id
    rows = units(c, b, s.root)
    n = len(s.prior)
    check(
        n < len(rows) and segment(rows[n], s.prior) == s and graph.head(c, b) == snapshot,
        "stale_scene",
    )
    for row, part in zip(rows[:n], s.prior, strict=True):
        if store is not None:
            from novel.verify.extract import scene_result

            check(scene_result(c, store, snapshot, row["parent"]) == part, "changed_predecessor")
            continue
        task = graph.current(c, b, row["extract_task"])
        check(
            task["state"] == "done"
            and task["result_ref"] == part.digest
            and row["writer"] == part.candidate.writer,
            "changed_predecessor",
        )


def save(c, store, now, unit, request, m, raw, text):
    current(c, now, unit)
    b = now.book_id
    if "selection" in m:
        check(
            unit.first == 1
            and unit.last == m["last_scene"]
            and not unit.prior
            and text.sha256 == m["text_sha256"],
            "wrong_trial_range",
        )
        handoff._proof(c, b, m)
    sources.register(c, store, raw, text, branch=m["branch"])
    n = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    graph.report(c, b, unit.parent, request.fingerprint)
    graph.approve(c, b, unit.parent)
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                n, "check", now.snapshot_id, "提取本场暂记", "V01.scene", chapter=m["chapter"]
            ),
        ),
        (graph.Edge(n, *handoff.prerequisite(m, unit.parent)),),
    )
    result = c.execute(
        """UPDATE scene_units SET writer=?,manifest=?,extract_task=?
        WHERE book_id=? AND parent=? AND active=1 AND writer IS NULL""",
        (m["writer"], canonical(m), n, b, unit.parent),
    )
    check(result.rowcount == 1, "scene_already_written")
    return Change(now, (RecordRef(b, "场稿", m["writer"], m["revision"]),), successors=(n,))


def load(c, store, snapshot, parent):
    b = snapshot.book_id
    row = c.execute(
        """SELECT s.*,r.input_sha256,t.result_ref,t.state FROM scene_units s
        JOIN tasks t ON t.book_id=s.book_id AND t.task_id=s.parent
        JOIN receipts r ON r.book_id=s.book_id AND r.task_id=s.parent AND r.actual=t.snapshot_id
        AND r.operation='scene_handoff' AND r.request_id='候选'||s.parent
        WHERE s.book_id=? AND s.parent=? AND s.active=1 AND t.snapshot_id=?""",
        (b, parent, snapshot.snapshot_id),
    ).fetchone()
    check(row and row["state"] == "done" and graph.head(c, b) == snapshot, "stale_scene")
    m = json.loads(row["manifest"])
    writer, rev, branch = m["writer"], m["revision"], m["branch"]
    check(
        row["writer"] == writer
        and m["scene"] == row["first_scene"]
        and m["last_scene"] == row["last_scene"]
        and m["chain"] == row["chain"]
        and handoff._request(snapshot, parent, m).fingerprint
        == row["input_sha256"]
        == row["result_ref"],
        "changed_scene",
    )
    source = Source(Domain.CANDIDATE, b, writer, rev, branch)
    version = sources.load(c, store, source, branch=branch)
    check(version.text.sha256 == m["text_sha256"], "changed_scene")
    text = store.read(version.text).decode()
    handoff._selected(c, b, m, text[m["prefix_end"] :])
    return handoff.Candidate(
        parent,
        writer,
        m["chapter"],
        branch,
        rev,
        m["chars"],
        version,
        text,
        row["extract_task"],
        None,
        m,
    )


def signature(plan, first, last, epoch, prior, moment, limit, context):
    return fingerprint(
        [
            plan.receipt,
            plan.branch,
            first,
            last,
            epoch,
            [p.digest for p in prior],
            moment,
            limit,
            context,
        ]
    )


def disclosure(compiled):
    """W01 reviews prior book disclosures. Do not retain external original texts."""
    return "\n".join(
        f"{b.slot}　{b.text}" for b in compiled.manifest if b.scope not in ("external", "question")
    )


def history(c, snapshot, unit, *, before=None):
    from novel.prompts.compile import Block

    # Include actual prior sends, even when a scene has since been replaced.
    rows = c.execute(
        """SELECT s.parent,s.manifest,r.input_sha256
        FROM scene_units s JOIN receipts r ON r.book_id=s.book_id AND r.task_id=s.parent
        AND r.operation='scene_handoff' AND r.actual=?
        WHERE s.book_id=? AND s.root=? AND s.parent<? ORDER BY s.parent""",
        (
            snapshot.snapshot_id,
            snapshot.book_id,
            unit.root,
            unit.parent if before is None else before,
        ),
    )
    prior = []
    for task, raw, pin in rows:
        m = json.loads(raw)
        check(handoff._request(snapshot, task, m).fingerprint == pin, "changed_disclosure")
        for x in m["calls"]:
            prior.append(
                Block(
                    "既发材料",
                    x["disclosure"],
                    RecordRef(snapshot.book_id, "场稿实发", x["task"], x["revision"]),
                    scope="private",
                    reason=x["packet"],
                )
            )
    return tuple(prior)
