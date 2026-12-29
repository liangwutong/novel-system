"""Read the selected V01 turns and bind all evidence to an immutable U05 completion."""

import json
from dataclasses import dataclass, field

from novel.core.material import Request, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile.model import canonical
from novel.workflow import graph
from novel.writing.draft.handoff import Candidate, load

from .evidence import Located, unique, verify
from .materials import remaining
from .protocol import Extract


@dataclass(frozen=True)
class Aggregate:
    candidate: Candidate
    coverage: tuple[Span, ...]
    changes: tuple[Located, ...] = field(repr=False)
    doubts: tuple[Located, ...] = field(repr=False)
    unfinished: tuple[Located, ...] = field(repr=False)
    digest: str
    batches: int = 1


def save(c, req, batch, writer, ref, value, verified, candidate):
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies WHERE book_id=? AND task_id=?
                AND result_ref=? AND status='accepted'""",
        (req.book_id, req.task_id, ref),
    ).fetchone()[0]
    anchors = canonical(verified.anchors(candidate.version))
    response = canonical(value.model_dump())
    digest = fingerprint([req.payload["manifest"], ref, response, anchors])
    c.execute(
        "INSERT INTO candidate_extract_outputs VALUES(?,?,?,?,?,?,?,?,?)",
        (req.book_id, writer, batch, req.task_id, attempt, ref, response, anchors, digest),
    )


def history(c, candidate, *, offset=0):
    # The joined text reuses the last writer at a new revision. Only N01 can merge it.
    check(("segments" in candidate.manifest) == (offset > 0), "assembled_scene_requires_merge")
    book = candidate.version.text.source.owner_id
    rows = c.execute(
        """SELECT b.*,o.result_ref,o.digest,o.response,o.anchors,t.state,t.result_ref AS selected,
           d.status,d.content FROM candidate_extract_batches b LEFT JOIN candidate_extract_outputs o
              USING(book_id,writer,batch,task_id) JOIN tasks t ON t.book_id=b.book_id AND t.task_id=b.task_id
              AND t.parent=? LEFT JOIN dispatch_replies d ON d.book_id=o.book_id AND d.task_id=o.task_id
              AND d.attempt=o.attempt AND d.result_ref=o.result_ref
              WHERE b.book_id=? AND b.writer=? ORDER BY b.batch""",
        (candidate.extract_task, book, candidate.writer),
    )
    coverage = []
    turns = []
    pins = []
    pending = None
    for row in rows:
        number = offset + len(turns) + 1
        check(
            not pending and row["batch"] == number and row["first_no"] == len(coverage) + 1,
            "unexpected_batch",
        )
        if not row["result_ref"]:
            pending = row
            continue
        manifest = json.loads(row["manifest"])
        value = Extract.model_validate_json(row["response"])
        check(
            row["state"] == "done"
            and row["selected"] == row["result_ref"]
            and row["status"] == "accepted"
            and canonical(json.loads(row["content"])) == row["response"]
            and manifest["candidate"] == fingerprint(candidate.manifest)
            and fingerprint(
                [fingerprint(manifest), row["result_ref"], row["response"], row["anchors"]]
            )
            == row["digest"],
            "changed_extract",
        )
        owned = tuple(Span(*s) for s in manifest["owned"])
        checked = verify(value, candidate, number, row["first_no"], owned)
        check(canonical(checked.anchors(candidate.version)) == row["anchors"], "changed_anchors")
        coverage.extend(owned)
        turns.append(checked)
        pins.append(row["digest"])
    return tuple(coverage), turns, pins, pending


def aggregate(c, snapshot, candidate):
    spans, turns, pins, pending = history(c, candidate)
    check(turns and not pending and not remaining(candidate, spans), "unfinished_extract")
    digest = fingerprint([candidate.manifest, pins])
    req = Request(
        snapshot.book_id,
        "planning",
        candidate.extract_task,
        f"变化{candidate.writer}",
        snapshot,
        dict(digest=digest),
        branch=candidate.branch,
    )
    out = Aggregate(
        candidate,
        spans,
        tuple(unique(r for turn in turns for r in turn.changes)),
        tuple(unique(r for turn in turns for r in turn.doubts)),
        tuple(unique(turns[-1].unfinished)),
        digest,
        len(turns),
    )
    return req, out


def results(c, store, snapshot, parent):
    obj = load(c, store, snapshot, parent)
    if "segments" in obj.manifest:
        from novel.verify.coverage import merged

        return confirmed(c, snapshot, *merged(c, store, snapshot, obj))
    return completed(c, snapshot, obj)


def scene_result(c, store, snapshot, parent) -> Aggregate:
    from novel.writing.scenes.ledger import load as load_scene

    return completed(c, snapshot, load_scene(c, store, snapshot, parent))


def completed(c, snapshot, candidate):
    return confirmed(c, snapshot, *aggregate(c, snapshot, candidate))


def confirmed(c, snapshot, req, out):
    row = c.execute(
        """SELECT input_sha256 FROM receipts WHERE book_id=? AND operation='candidate_extract'
            AND request_id=? AND task_id=? AND actual=?""",
        (snapshot.book_id, req.request_id, req.task_id, snapshot.snapshot_id),
    ).fetchone()
    task = graph.current(c, snapshot.book_id, req.task_id)
    check(
        row
        and row["input_sha256"] == req.fingerprint
        and task["state"] == "done"
        and task["result_ref"] == out.digest,
        "uncommitted_extract",
    )
    return out
