"""The only book publication boundary. Callers supply a short, local business writer."""

import json
from collections.abc import Callable
from dataclasses import astuple, dataclass, fields
from hashlib import sha256
from sqlite3 import Connection

from novel.core.material import RecordRef, Request, Versions
from novel.core.material.model import identifier, number
from novel.core.runtime import LogicalKey, Phase, Runtime, Scope
from novel.storage.sqlite import Database

from .outbox import Conflict, Consumer, Delivery, Effect, deliver, pending

__all__ = [
    "Change",
    "Committer",
    "Conflict",
    "Consumer",
    "Delivery",
    "Effect",
    "Receipt",
    "deliver",
    "pending",
]


@dataclass(frozen=True, slots=True)
class Change:
    versions: Versions
    outputs: tuple[RecordRef, ...]
    mapping: tuple[tuple[int, int], ...] = ()
    successors: tuple[int, ...] = ()
    effects: tuple[Effect, ...] = ()


@dataclass(frozen=True, slots=True)
class Receipt:
    receipt_id: str
    operation: str
    request_id: str
    input_sha256: str
    key: LogicalKey
    actual: Versions
    outputs: tuple[RecordRef, ...]
    mapping: tuple[tuple[int, int], ...]
    successors: tuple[int, ...]


type Writer = Callable[[Connection, Versions], Change]
type Guard = Callable[[Connection], bool]


def _require(condition, reason):
    if not condition:
        raise Conflict(reason)


def _snapshot(c, book, ref=None):
    if ref is None:
        row = c.execute(
            "SELECT s.* FROM book_head h JOIN book_snapshots s USING(book_id,snapshot_id) WHERE h.book_id=?",
            (book,),
        ).fetchone()
        if row is None:
            return None
    else:
        row = c.execute(
            "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (book, ref)
        ).fetchone()
        _require(row is not None, "unknown_snapshot")
    return Versions(**row)


def _save(c, v):
    c.execute("INSERT INTO book_snapshots VALUES(?,?,?,?,?,?,?,?,?)", astuple(v))


def _validate(change, current, operation):
    v = change.versions
    _require(v.book_id == current.book_id, "wrong_book")
    _require(v.last_chapter == current.last_chapter + (operation == "lock"), "chapter_order")
    for field in fields(Versions)[2:]:
        _require(getattr(v, field.name) >= getattr(current, field.name), "revision_regression")
    _require(change.outputs and all(x.book_id == v.book_id for x in change.outputs), "wrong_output")
    _require(len(set(change.outputs)) == len(change.outputs), "duplicate_output")
    for a, b in change.mapping:
        number(a, 1)
        number(b, 1)
    _require(len(dict(change.mapping)) == len(change.mapping), "ambiguous_mapping")
    for task in change.successors:
        number(task, 1)
    for job in change.effects:
        identifier(job.kind)
        _require(isinstance(job.ref, str) and job.ref.strip(), "missing_ref")


def _chapter(c, req, receipt_id, chapter):
    final = req.payload.get("final")
    _require(isinstance(final, tuple) and len(final) == 3, "missing_final")
    local, revision, digest = final
    number(local, 1)
    number(revision)
    row = c.execute(
        "SELECT text_sha256 FROM sources WHERE book_id=? AND domain='final' AND local_id=? AND revision=? AND branch='' AND text_size>0",
        (req.book_id, local, revision),
    ).fetchone()
    _require(row and row[0] == digest, "final_mismatch")
    c.execute(
        "INSERT INTO chapters(book_id,chapter_no,receipt_id,local_id,revision) VALUES(?,?,?,?,?)",
        (req.book_id, chapter, receipt_id, local, revision),
    )


class Committer:
    def __init__(self, db: Database, runtime: Runtime):
        self.db = db
        self.runtime = runtime
        self.book = db.identity.book_id
        _require(self.book and runtime.scope.subject == db.identity.subject, "wrong_scope")

    def current(self) -> Versions | None:
        return self.db.read(lambda c: _snapshot(c, self.book))

    def snapshot(self, ref: str) -> Versions:
        return self.db.read(lambda c: _snapshot(c, self.book, ref))

    def _lookup(self, c, operation, req):
        row = c.execute(
            "SELECT * FROM receipts WHERE book_id=? AND operation=? AND request_id=?",
            (self.book, operation, req.request_id),
        ).fetchone()
        if row is None:
            return None
        self.runtime.require_scope(Scope(row["space"], row["subject"], row["config_fingerprint"]))
        _require(row["input_sha256"] == req.fingerprint, "changed_input")
        tasks = c.execute(
            "SELECT task_id FROM successors WHERE book_id=? AND receipt_id=? ORDER BY position",
            (self.book, row["receipt_id"]),
        )
        return Receipt(
            str(row["receipt_id"]),
            operation,
            req.request_id,
            row["input_sha256"],
            LogicalKey(*json.loads(row["logical_key"])),
            _snapshot(c, self.book, row["actual"]),
            tuple(RecordRef(*r) for r in json.loads(row["outputs"])),
            tuple(map(tuple, json.loads(row["mapping"]))),
            tuple(t[0] for t in tasks),
        )

    def lookup(self, operation: str, req: Request) -> Receipt | None:
        _require(req.book_id == self.book, "wrong_book")
        receipt = self.db.read(lambda c: self._lookup(c, operation, req))
        if receipt:
            self.runtime.ids.bind(receipt.key, receipt.receipt_id)
        return receipt

    def accept(self, req: Request, *, reserved_book: str, write: Writer) -> Receipt:
        """U08 supplies the book already reserved by subject, request and input digest."""
        _require(reserved_book == self.book, "wrong_reservation")
        return self._commit("accept", req, None, write, None, None, 1)

    def apply(
        self,
        operation: str,
        req: Request,
        *,
        guard: Guard,
        write: Writer,
        depends: frozenset[str] | None = None,
        key: LogicalKey | None = None,
        attempt: int = 1,
    ) -> Receipt:
        identifier(operation)
        _require(operation not in ("accept", "lock"), "dedicated_writer")
        return self._commit(operation, req, guard, write, depends, key, attempt)

    def lock(
        self,
        req: Request,
        *,
        guard: Guard,
        write: Writer,
        key: LogicalKey | None = None,
        attempt: int = 1,
    ) -> Receipt:
        """Reserved for the chapter service. No partial version matching on a lock."""
        return self._commit("lock", req, guard, write, None, key, attempt)

    def _commit(self, operation, req, guard, write, depends, key, attempt):
        _require(req.book_id == self.book, "wrong_book")
        rt = self.runtime
        domain = f"{self.book}.receipt"
        key = key or LogicalKey(
            domain, req.run_id, req.request_id, operation, req.branch or "root", 1
        )
        _require(key.domain == domain and key.operation == operation, "wrong_key")

        def transact(c):
            old = self._lookup(c, operation, req)
            if old:
                _require(old.key == key, "changed_key")
                return old, False
            current = _snapshot(c, self.book)
            if operation == "accept":
                _require(
                    current is None
                    and req.expected == Versions(self.book, "origin", 0, 0, 0, 0, 0, 0, 0),
                    "book_exists",
                )
                current = req.expected
                _save(c, current)
            else:
                _require(
                    current is not None and req.expected.matches(current, depends), "stale_snapshot"
                )
                if depends is not None:
                    _require(
                        _snapshot(c, self.book, req.expected.snapshot_id) == req.expected,
                        "forged_snapshot",
                    )
                _require(guard and guard(c) is True, "lost_execution")
            change = write(c, current)
            rt.hit(Phase.AFTER_WRITE, key, attempt)
            _validate(change, current, operation)
            v = change.versions
            if v != current:
                _save(c, v)
            c.execute(
                "INSERT INTO book_head VALUES(?,?) ON CONFLICT(book_id) DO UPDATE SET snapshot_id=excluded.snapshot_id",
                (self.book, v.snapshot_id),
            )
            rid = c.execute(
                """INSERT INTO receipts(book_id,operation,request_id,input_sha256,
                         space,subject,config_fingerprint,task_id,expected,previous,actual,
                         logical_key,outputs,mapping,successor_count,effect_count,committed_utc)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    self.book,
                    operation,
                    req.request_id,
                    req.fingerprint,
                    *astuple(rt.scope),
                    req.task_id,
                    req.expected.snapshot_id,
                    current.snapshot_id,
                    v.snapshot_id,
                    json.dumps(astuple(key)),
                    json.dumps([astuple(out) for out in change.outputs]),
                    json.dumps(change.mapping),
                    len(change.successors),
                    len(change.effects),
                    rt.clock.utc_now().isoformat(),
                ),
            ).lastrowid
            c.executemany(
                "INSERT INTO successors VALUES(?,?,?,?)",
                ((self.book, rid, i, t) for i, t in enumerate(change.successors)),
            )
            for i, effect in enumerate(change.effects):
                token = sha256(
                    f"{rt.scope.subject}:{self.book}:{operation}:{req.fingerprint}:{i}".encode()
                ).hexdigest()
                c.execute(
                    "INSERT INTO outbox(book_id,id,receipt_id,position,kind,ref) VALUES(?,?,?,?,?,?)",
                    (self.book, token, rid, i, effect.kind, effect.ref),
                )
            if operation == "lock":
                _chapter(c, req, rid, v.last_chapter)
            saved = self._lookup(c, operation, req)
            rt.hit(Phase.BEFORE_COMMIT, key, attempt)
            if operation != "accept":
                _require(guard(c) is True, "lost_execution")
            return saved, True

        receipt, created = self.db.write(transact)
        if created:
            rt.hit(Phase.AFTER_COMMIT, key, attempt)
        rt.ids.bind(receipt.key, receipt.receipt_id)
        return receipt
