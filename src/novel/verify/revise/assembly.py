"""Only a verified splice becomes a new complete candidate. A refused patch keeps its evidence."""

import json
import re

from novel.core.material import Domain, Kind, MaterialError, RecordRef, Request, Source
from novel.core.material.model import check
from novel.prompts.compile import Block
from novel.storage.commit import Change
from novel.workflow import graph
from novel.writing import receive
from novel.writing.draft import handoff


def previous(c, book, chapter, turn, snapshot, branch):
    rows = c.execute(
        """SELECT p.*,a.input_sha256,t.revision,t.state,r.input_sha256 signed,h.parent,h.manifest
        FROM candidate_repairs p JOIN writing_candidates w ON w.book_id=p.book_id AND w.task_id=p.writer
        JOIN task_calls a ON a.book_id=p.book_id AND a.task_id=p.writer AND a.attempt=w.attempt JOIN tasks t ON t.book_id=p.book_id AND t.task_id=p.writer
        JOIN receipts r ON r.book_id=p.book_id AND r.task_id=p.assembly
          AND r.operation IN ('candidate_handoff','candidate_refusal')
        LEFT JOIN candidate_handoffs h ON h.book_id=p.book_id AND h.writer=p.writer
        WHERE p.book_id=? AND p.chapter=? AND p.turn<? ORDER BY p.turn""",
        (book, chapter, turn),
    )
    blocks = []
    for row in rows:
        message = row["disclosure"]
        check(
            message and row["state"] == "done" and row["turn"] == len(blocks) + 1,
            "incomplete_repair",
        )
        bound = proof(row, row["input_sha256"], message, row["outcome"])
        if row["outcome"] == "replaced":
            check(
                row["manifest"]
                and json.loads(row["manifest"])["repair"] == bound
                and handoff._request(
                    snapshot, row["parent"], json.loads(row["manifest"])
                ).fingerprint
                == row["signed"],
                "changed_disclosure",
            )
        else:
            check(
                row["signed"] == refusal(row, snapshot, branch, bound).fingerprint,
                "changed_disclosure",
            )
        blocks.append(
            Block(
                "既发材料",
                message,
                RecordRef(book, "返修实发", row["writer"], row["revision"]),
                scope="private",
                reason=row["input_sha256"],
            )
        )
    check(len(blocks) == turn - 1, "incomplete_repair")
    return tuple(blocks)


def changes(c, release, candidate, *, completed_only=False):
    book, chapter, snapshot = release.book, candidate.chapter, release.snapshot
    turns = c.execute(
        """SELECT count(*) FROM candidate_repairs p JOIN tasks t
        ON t.book_id=p.book_id AND t.task_id=p.writer
        WHERE p.book_id=? AND p.chapter=? AND t.snapshot_id=?
        AND (NOT ? OR (p.outcome IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM terminal_reviews r WHERE r.book_id=p.book_id
            AND r.writer=? AND r.task_id<p.writer)))""",
        (book, chapter, snapshot.snapshot_id, completed_only, candidate.writer),
    ).fetchone()[0]
    return previous(c, book, chapter, turns + 1, snapshot, candidate.branch) if turns else ()


def proof(row, packet, message, outcome):
    return dict(
        prior=row["prior"],
        turn=row["turn"],
        review=row["review"],
        overlap=row["overlap"],
        targets=json.loads(row["targets"]),
        patch=row["patch"],
        packet=packet,
        disclosure=handoff._hash(message),
        outcome=outcome,
    )


def refusal(row, snapshot, branch, bound):
    return Request(
        snapshot.book_id,
        "planning",
        row["assembly"],
        f"拒收{row['assembly']}",
        snapshot,
        bound,
        branch=branch,
    )


def commit(run, row, draft, area, *, retain=False):
    from .patch import splice

    r = run.release
    prior = run.candidate
    saved, call = handoff._read_call(r, draft)
    check(saved.status == "accepted" and saved.result.reply, "unfinished_repair")
    replacement = saved.result.reply.content
    packet = draft._packet(r.writing)
    message = packet.compiled.system + "\n" + packet.compiled.user
    try:
        text = splice(area, prior, replacement)
        outcome = "replaced"
    except MaterialError as error:
        outcome = "unchanged" if str(error) == "unchanged" else "invalid"
        text = None
    if retain and text is not None:
        # Keep disclosure and the spent turn without publishing a discarded trial.
        text, outcome = None, "invalid"
    bound = proof(row, draft.fingerprint, message, outcome)
    writer, revision = row["writer"], draft.scene.revision
    grouped = "segments" in prior.manifest
    if grouped:
        # Preserve the W04 group map. Only paragraphs inside the approved unit moved.
        call["repair_scene"] = draft.scene.number
        call["paragraph_delta"] = (
            len(re.findall(r"\r\n?|\n", replacement)) + 1 - len(area.original.spans)
        )
    manifest = dict(
        prior.manifest,
        writer=writer,
        revision=revision,
        assembly=row["assembly"],
        repair=bound,
        calls=[*prior.manifest["calls"], call],
    )
    if grouped:
        manifest.pop("writer_revision", None)
    if text is not None:
        manifest.update(chars=receive.count(text), text_sha256=handoff._hash(text))
        req = handoff._request(r.snapshot, prior.parent, manifest)
        origin = Source(Domain.CANDIDATE, r.book, writer, revision, prior.branch)
        files = tuple(r.store.put(origin, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
        operation = "candidate_handoff"
    else:
        req = refusal(row, r.snapshot, prior.branch, bound)
        operation = "candidate_refusal"
    lease = run._claim(row["assembly"])

    def save(c, current):
        run._bound(c)
        if "selection" in prior.manifest:
            r.restore(c, prior.parent)
        r.gateway.approval.require_packet(
            draft.job.request, prior.chapter, draft.fingerprint, connection=c
        )
        handoff._selected(c, r.book, dict(manifest, scene=draft.scene.number), replacement)
        n = c.execute(
            """UPDATE candidate_repairs SET disclosure=?, outcome=? WHERE book_id=? AND writer=? AND outcome IS NULL AND patch=?""",
            (message, outcome, r.book, writer, area.digest),
        )
        check(n.rowcount == 1, "repair_changed")
        if text is None:
            graph.report(c, r.book, req.task_id, req.fingerprint)
            graph.approve(c, r.book, req.task_id)
            return Change(current, (RecordRef(r.book, "拒收返修", writer, revision),))
        return handoff.register(c, r.store, current, prior.parent, req, manifest, *files)

    r.gateway.committer.apply(operation, req, guard=r.service.guard(lease, req), write=save)
    return run.result() if text is not None else outcome
