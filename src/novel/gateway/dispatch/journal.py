"""T05. Book-local replay of a vetted response, independent of U07 lease advancement."""

import hashlib
import json
from dataclasses import asdict, dataclass, field

from novel.core.material.model import digest
from novel.gateway.probes import lookup
from novel.gateway.providers.response import Result, Usage
from novel.gateway.schema import Reply
from novel.prompts import RoundKey
from novel.prompts.compile.model import canonical
from novel.storage.sqlite import Database
from novel.workflow.lease import Call


class JournalError(ValueError):
    """Fixed codes only. Never include any response payload."""


@dataclass(frozen=True, slots=True)
class Saved:
    result_ref: str
    status: str
    key: RoundKey
    fingerprint: str
    result: Result
    context: dict | None = field(default=None, repr=False, compare=False)


def _identity(call):
    # State and selected reference can change between saving, receipt and takeover.
    return (
        call.book_id,
        call.task_id,
        call.attempt,
        call.call_id,
        call.input_sha256,
        call.reservation,
        call.deadline.isoformat(),
    )


def _ref(subject, identity, fields):
    return hashlib.sha256(canonical((subject, identity, fields)).encode()).hexdigest()


def _slot(c, subject, identity, expected):
    row = c.execute(
        """SELECT t.state,t.result_ref AS selected,r.result_ref,r.status,r.fingerprint,
                  r.metadata,r.content
           FROM task_calls AS t LEFT JOIN dispatch_replies AS r USING(book_id,task_id,attempt)
           WHERE t.book_id=? AND t.task_id=? AND t.attempt=? AND t.call_id=?
             AND t.input_sha256=? AND t.reservation=? AND t.deadline_utc=?""",
        identity,
    ).fetchone()
    if row is None:
        raise JournalError("wrong_call")
    if row["status"] == "accepted" and row["state"] in ("fragment", "rejected"):
        raise JournalError("call_status_conflict")
    ref = row["result_ref"]
    if any(link is not None and link != ref for link in (expected, row["selected"])):
        raise JournalError("wrong_result_ref")
    if ref is not None:
        fields = row["status"], row["fingerprint"], row["metadata"], row["content"]
        if _ref(subject, identity, fields) != ref:
            if row["status"] == "revoked" and row["content"] is None:
                raise JournalError("revoked")
            raise JournalError("corrupt_reply")
    return row


def _context(packet, *, recovered):
    # No block names, record identifiers, text or request/response payloads.
    compiled, wire = packet.compiled, packet.wire
    route, usage = wire.route, compiled.usage
    # A repair envelope reuses the original Compiled object with a different body.
    fit = None if recovered or packet.correction else compiled.fit
    return {
        "purpose": compiled.purpose,
        "requested_model": route.model,
        "reasoning": route.reasoning,
        "stream": wire.stream,
        "wire_bytes": len(wire.body),
        "route_window": route.window,
        "window": usage.window,
        "margin": usage.margin,
        "output_limit": route.max_output,
        "estimated_input": usage.input_tokens,
        "input_bound": wire.input_bound,
        "remaining": usage.window - usage.margin - route.max_output - usage.input_tokens,
        "external_use": compiled.reading.use.mode.value if compiled.reading else None,
        "fit": asdict(fit) if fit else None,
        "correction": packet.correction is not None,
        "reconstructed": recovered,
    }


def store(
    db: Database,
    call: Call,
    key: RoundKey,
    fingerprint: str,
    result: Result,
    *,
    status: str,
    retain: bool,
    packet=None,
    recovered=False,
) -> str:
    """Require a send intent, preserve only permitted output and never replace a prior reply."""
    digest(fingerprint)
    reply = result.reply
    content = None
    if (
        retain is True
        and status != "revoked"
        and reply
        and not reply.refusal
        and not reply.tool_calls
    ):
        content = reply.content
    calls = ()
    if key == lookup.KEY and status == "accepted" and result.status == "unexpected_tool":
        if not (
            retain
            and reply
            and len(reply.tool_calls) == 1
            and reply.finish_reason == "tool_calls"
            and result.usage
            and not reply.content
            and not reply.refusal
        ):
            raise JournalError("tool_reply")
        content, calls = "", reply.tool_calls
    elif status == "accepted" and (
        result.status != "ok"
        or not content
        or reply.finish_reason != "stop"
        or result.usage is None
    ):
        raise JournalError("incomplete_reply")
    metadata = canonical(
        {
            "key": asdict(key),
            **({"context": _context(packet, recovered=recovered)} if packet else {}),
            **({"tool_calls": calls} if calls else {}),
            "status": result.status,
            "request_id": result.request_id,
            "model": result.model,
            **(
                {"system_fingerprint": result.system_fingerprint}
                if result.system_fingerprint
                else {}
            ),
            "usage": asdict(result.usage) if result.usage is not None else None,
            "elapsed_ns": result.elapsed_ns,
            "finish_reason": reply.finish_reason if reply else None,
        }
    )
    fields = status, fingerprint, metadata, content
    identity = _identity(call)
    ref = _ref(db.identity.subject, identity, fields)

    def insert(c):
        row = _slot(c, db.identity.subject, identity, call.result_ref)
        if row["result_ref"] is not None:
            if row["result_ref"] != ref:
                raise JournalError("reply_conflict")
            return ref
        if row["state"] != "unknown":
            raise JournalError("resolved_call")
        c.execute(
            "INSERT INTO dispatch_replies VALUES(?,?,?,?,?,?,?,?)", (*identity[:3], ref, *fields)
        )
        return ref

    return db.write(insert)


def load(db: Database, call: Call) -> Saved | None:
    """Return evidence only. The caller must recheck scope and obtain U07 authority."""
    row = db.read(lambda c: _slot(c, db.identity.subject, _identity(call), call.result_ref))
    if row["result_ref"] is None:
        return None
    meta = json.loads(row["metadata"])
    key = RoundKey(**meta.pop("key"))
    finish = meta.pop("finish_reason")
    context = meta.pop("context", None)
    calls = tuple(meta.pop("tool_calls", ()))
    reply = Reply(row["content"], finish, tool_calls=calls) if row["content"] is not None else None
    if meta["usage"] is not None:
        meta["usage"] = Usage(**meta["usage"])
    result = Result(reply=reply, **meta)
    return Saved(row["result_ref"], row["status"], key, row["fingerprint"], result, context)


def selected(c, book, task, ref, key):
    """Read an accepted, selected reply inside the caller's transaction, including after a crash."""
    link = c.execute(
        """SELECT a.book_id,a.task_id,a.attempt,a.call_id,a.input_sha256,
                     a.reservation,a.deadline_utc,i.subject
                 FROM task_calls a JOIN tasks t USING(book_id,task_id)
                 JOIN storage_identity i USING(book_id)
                 WHERE a.book_id=? AND a.task_id=? AND a.state='complete'
                   AND t.result_ref=a.result_ref AND a.result_ref=?""",
        (book, task, ref),
    ).fetchone()
    if not link:
        raise JournalError("unselected_reply")
    row = _slot(c, link["subject"], tuple(link)[:-1], ref)
    if row["status"] != "accepted" or json.loads(row["metadata"])["key"] != asdict(key):
        raise JournalError("wrong_reply")
    return row["content"]
