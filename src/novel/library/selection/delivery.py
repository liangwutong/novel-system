"""Learning workspace only. Store ranges with the task, confirm them with the reply."""

import json
from dataclasses import asdict, dataclass

from novel.core.material import RecordRef
from novel.core.rights import Window
from novel.core.rights.policy import fingerprint, require
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .review import bounds


@dataclass(frozen=True, slots=True)
class Event:
    task: int
    attempt: int | None
    candidate: int
    version: str
    role: str
    mode: str
    receiver: str
    status: str
    planned: tuple[Window, ...]
    sent: tuple[Window, ...]
    received: tuple[Window, ...]
    cited: tuple[Window, ...]


def _encode(items):
    return canonical([bounds(w) for w in items])


def _decode(raw):
    return tuple(Window(*a) for a in json.loads(raw)) if raw else ()


def events(db):
    """Audit only. A pending call is not evidence of successful delivery."""
    rows = db.read(
        lambda c: c.execute("""
        SELECT w.*,a.attempt,a.state,r.status,t.result_ref=r.result_ref AS adopted,t.state AS task_state
        FROM learning_windows w JOIN tasks t USING(book_id,task_id)
        LEFT JOIN task_calls a USING(book_id,task_id)
        LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt)
        LEFT JOIN receipts s ON s.book_id=w.book_id AND s.task_id=w.task_id AND s.operation='dispatch'
        ORDER BY s.receipt_id IS NULL,s.receipt_id,w.task_id,a.attempt,w.candidate""").fetchall()
    )
    out = []
    for row in rows:
        planned = _decode(row["planned"])
        state = row["state"]
        confirmed = state in ("fragment", "complete") and row["status"] is not None
        status = row["status"] if confirmed else state or "planned"
        valid = status == "accepted" and row["adopted"] and row["task_state"] == "done"
        if status == "accepted" and not valid:
            status = "uncommitted"
        out.append(
            Event(
                row["task_id"],
                row["attempt"],
                row["candidate"],
                row["version"],
                row["role"],
                row["mode"],
                row["receiver"],
                status,
                planned,
                planned if confirmed else (),
                _decode(row["received"]) if valid else (),
                _decode(row["cited"]) if valid else (),
            )
        )
    return tuple(out)


def send(gateway, job, frame, *, historical=False, packet=None):
    packet = packet or gateway.prepare(job)
    frame.bind(packet.compiled.reading)
    scope = packet.frozen.fingerprint
    req = job.request
    service = gateway.service
    db, book, task = service.db, service.book, req.task_id
    role, mode = job.schema.key.card, job.schema.key.mode
    pins = tuple(
        (
            book,
            task,
            ref.number,
            ref.version,
            role,
            mode,
            fingerprint(asdict(job.receiver)),
            _encode(ws),
        )
        for ref, ws in frame.plans()
    )

    def register(c):
        prior = c.execute(
            "SELECT state,scope,run_id FROM tasks WHERE book_id=? AND task_id=?", (book, task)
        ).fetchone()
        if prior:
            require(prior["scope"] == scope and prior["run_id"] == req.run_id, "selection_changed")
            stored = c.execute(
                "SELECT * FROM learning_windows WHERE book_id=? AND task_id=? ORDER BY candidate",
                (book, task),
            ).fetchall()
            require(tuple(r[:8] for r in stored) == pins, "changed_reading_plan")
            return prior["state"] == "done"
        require(not historical, "missing_gather")
        graph.add(
            c,
            book,
            req.run_id,
            (
                graph.Task(
                    task, "check", req.expected.snapshot_id, scope, role, optional=job.optional
                ),
            ),
        )
        c.executemany("INSERT INTO learning_windows VALUES(?,?,?,?,?,?,?,?,NULL,NULL)", pins)
        return False

    def save(c, head, answer, ref):
        for candidate, windows in frame.plans():
            received, cited = frame.verified(answer.value, candidate.number, windows)
            result = c.execute(
                """UPDATE learning_windows SET received=?,cited=?
                WHERE book_id=? AND task_id=? AND candidate=? AND received IS NULL""",
                (_encode(received), _encode(cited), book, task, candidate.number),
            )
            require(result.rowcount == 1, "missing_reading_plan")
        return Change(
            head, (RecordRef(book, "选例回包" if role == "L05" else "连读回包", task, 1),)
        )

    def claim(t):
        key = LogicalKey(
            f"{book}.task", role, "source", "selection" if role == "L05" else "read", "main", t
        )
        return service.claim(t, "原作选例" if role == "L05" else "原作连读", key)

    if not db.write(register):
        require(not historical, "uncommitted_gather")
        submit(gateway, job, claim, expected=scope, check=frame.check, write=save)
    row = db.read(lambda c: graph.current(c, book, task))
    call = service.latest(task)
    require(row["state"] == "done" and call and call.state == "complete", "selection_incomplete")
    saved = journal.load(db, call)
    require(
        saved
        and saved.status == "accepted"
        and saved.key == job.schema.key
        and saved.result_ref == row["result_ref"],
        "selection_receipt",
    )
    accepted = job.schema.receive(packet.compiled, saved.result.reply, check=frame.check)
    require(isinstance(accepted, Accepted), "selection_unverified")
    return accepted.value
