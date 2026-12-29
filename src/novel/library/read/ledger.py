"""Short SQLite reservations. Only positions, version pins and receipt digests persist."""

from dataclasses import dataclass

from pydantic import TypeAdapter

from novel.core.rights import RightsError
from novel.core.rights.policy import require

from .windows import Pin


class Interrupted(RuntimeError):
    """The same action can be resumed. Do not interpret this as no evidence."""


@dataclass(frozen=True, slots=True)
class Receipt:
    queries: int
    reads: int
    pages: tuple[Pin, ...]
    excluded: tuple[int, ...]


codec = TypeAdapter(Receipt)


@dataclass(frozen=True, slots=True)
class State:
    saved: dict[str, Receipt]
    pending: tuple[str, str, int] | None
    queries: int
    expansions: int
    stopped: bool


class Ledger:
    def __init__(self, db, anonymous, identity, scope, queries, reads):
        self.db, self.anonymous = db, anonymous
        self.identity, self.scope = identity, scope
        self.queries, self.reads = queries, reads

    def _load(self, c, history=None):
        rows = c.execute(
            "SELECT rowid,* FROM library_reads WHERE anonymous=? ORDER BY rowid", (self.anonymous,)
        )
        saved = {}
        pending = None
        queries, expansions = self.queries, self.reads - 1
        stopped = False
        for row in rows:
            require(
                row["request"] == self.identity and row["scope"] == self.scope, "changed_admission"
            )
            key = row["operation"]
            if row["status"] in ("pending", "interrupted"):
                pending = (key, row["status"], row["rowid"])
                continue
            try:
                receipt = codec.validate_json(row["result"], strict=True)
                require((receipt.queries, receipt.reads) == (self.queries, self.reads))
                require(codec.dump_json(receipt).decode() == row["result"])
            except ValueError:
                raise RightsError("invalid_read_receipt") from None
            saved[key] = receipt
            if row["kind"] == "expand":
                expansions -= 1
            else:
                queries -= 1
            if not receipt.pages and not queries:
                stopped = True
            if history is not None:
                history.append(
                    State(
                        saved.copy(),
                        None,
                        queries,
                        expansions,
                        stopped or not (queries or expansions),
                    )
                )
        require(queries >= 0 and expansions >= 0, "invalid_read_receipt")
        return State(saved, pending, queries, expansions, stopped or not (queries or expansions))

    def load(self):
        return self.db.read(self._load)

    def history(self):
        frames = []
        self.db.read(lambda c: self._load(c, frames))
        return frames

    def takeover(self, confirm):
        def work(c):
            pending = self._load(c).pending
            if pending and pending[1] == "pending":
                require(confirm(c, pending[0]) is True, "inactive_owner")
                self._interrupt(c, pending[0], pending[2])

        self.db.write(work)

    def reserve(self, state, key, kind):
        def begin(c):
            require(self._load(c) == state, "read_state_changed")
            if state.pending:
                require(state.pending[:2] == (key, "interrupted"), "read_pending")
                # A new rowid fences the original worker without changing the read receipt key.
                return c.execute(
                    """UPDATE library_reads SET status='pending',
                    rowid=(SELECT max(rowid)+1 FROM library_reads)
                    WHERE anonymous=? AND operation=? RETURNING rowid""",
                    (self.anonymous, key),
                ).fetchone()[0]
            return c.execute(
                "INSERT INTO library_reads VALUES (?,?,?,?,?,'pending',NULL)",
                (self.anonymous, self.identity, self.scope, key, kind),
            ).lastrowid

        return self.db.write(begin)

    def finish(self, key, owner, pins, excluded):
        receipt = Receipt(self.queries, self.reads, pins, excluded)
        status = "ok" if pins else "empty"

        def submit(c):
            cur = c.execute(
                """UPDATE library_reads SET status=?,result=?
               WHERE anonymous=? AND operation=? AND rowid=? AND status='pending'""",
                (status, codec.dump_json(receipt).decode(), self.anonymous, key, owner),
            )
            require(cur.rowcount == 1, "read_state_changed")
            return self._load(c)

        return self.db.write(submit)

    def _interrupt(self, c, key, owner):
        c.execute(
            """UPDATE library_reads SET status='interrupted'
           WHERE anonymous=? AND operation=? AND rowid=? AND status='pending'""",
            (self.anonymous, key, owner),
        )

    def interrupt(self, key, owner):
        self.db.write(lambda c: self._interrupt(c, key, owner))
