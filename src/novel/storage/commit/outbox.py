"""After-commit effects. The receiver owns the idempotency key across process loss."""

from dataclasses import dataclass
from typing import Protocol

from novel.storage.sqlite import Database


class Conflict(RuntimeError):
    """Stable failure code, never the contents of a book."""


@dataclass(frozen=True, slots=True)
class Effect:
    kind: str
    ref: str


@dataclass(frozen=True, slots=True)
class Delivery:
    id: str
    book_id: str
    receipt_id: str
    kind: str
    ref: str


class Consumer(Protocol):
    def lookup(self, job: Delivery) -> str | None: ...
    def apply_once(self, job: Delivery) -> str: ...


def _job(row):
    return Delivery(row["id"], row["book_id"], str(row["receipt_id"]), row["kind"], row["ref"])


def pending(db: Database) -> tuple[Delivery, ...]:
    return db.read(
        lambda c: tuple(
            _job(row)
            for row in c.execute(
                "SELECT * FROM outbox WHERE book_id=? AND ack IS NULL ORDER BY receipt_id,position",
                (db.identity.book_id,),
            )
        )
    )


def deliver(db: Database, job_id: str, consumer: Consumer) -> str:
    """No DB connection is held while calling the consumer. Unknown results stay pending."""
    args = (db.identity.book_id, job_id)
    select = "SELECT * FROM outbox WHERE book_id=? AND id=?"
    row = db.read(lambda c: c.execute(select, args).fetchone())
    if row is None:
        raise Conflict("unknown_delivery")
    if row["ack"] is not None:
        return row["ack"]
    job = _job(row)
    ack = consumer.lookup(job)
    if ack is None:
        ack = consumer.apply_once(job)
    if not isinstance(ack, str) or not ack.strip():
        raise Conflict("missing_ack")

    def confirm(c):
        c.execute("UPDATE outbox SET ack=? WHERE book_id=? AND id=? AND ack IS NULL", (ack, *args))
        if c.execute(select, args).fetchone()["ack"] != ack:
            raise Conflict("inconsistent_ack")
        return ack

    return db.write(confirm)
