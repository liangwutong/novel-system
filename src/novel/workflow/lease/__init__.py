"""Short, fenced task transactions. External calls never run on the SQL writer."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from threading import Event

from novel.core.material import Request
from novel.core.material.model import digest, identifier
from novel.core.runtime import LogicalKey, Phase, Runtime
from novel.storage.sqlite import Database
from novel.workflow import graph


class Lost(RuntimeError):
    """The task, authority or recovery step is not current."""


def require(condition, reason):
    if not condition:
        raise Lost(reason)


@dataclass(frozen=True, slots=True)
class Lease:
    book_id: str
    task_id: int
    worker: str
    fence: int
    until: datetime
    key: LogicalKey


@dataclass(frozen=True, slots=True)
class Call:
    book_id: str
    task_id: int
    call_id: str
    attempt: int
    input_sha256: str
    reservation: str
    deadline: datetime
    state: str = "unknown"
    result_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Step:
    task_id: int
    run_id: str
    action: str
    result_ref: str | None
    call: Call | None
    reason: str | None
    resume_when: str | None
    until: datetime | None


@dataclass(frozen=True, slots=True)
class ReceiptRef:
    operation: str
    request_id: str
    input_sha256: str
    receipt_id: str


@dataclass(frozen=True, slots=True)
class PendingRef:
    id: str
    receipt_id: str


@dataclass(frozen=True, slots=True)
class Recovery:
    receipts: tuple[ReceiptRef, ...]
    pending: tuple[PendingRef, ...]
    tasks: tuple[Step, ...]

    @property
    def ready(self):
        return tuple(
            t for t in self.tasks if t.action in ("execute", "verify", "reconcile", "fragment")
        )


def _call(row):
    if not row:
        return None
    return Call(
        row["book_id"],
        row["task_id"],
        row["call_id"],
        row["attempt"],
        row["input_sha256"],
        row["reservation"],
        datetime.fromisoformat(row["deadline_utc"]),
        row["state"],
        row["result_ref"],
    )


def _last(c, book, task_id):
    return c.execute(
        "SELECT * FROM task_calls WHERE book_id=? AND task_id=? ORDER BY attempt DESC LIMIT 1",
        (book, task_id),
    ).fetchone()


def _row(c, book, task_id):
    return c.execute(
        "SELECT * FROM task_leases WHERE book_id=? AND task_id=?", (book, task_id)
    ).fetchone()


def _until(row):
    if row and row["expires_utc"]:
        return datetime.fromisoformat(row["expires_utc"])
    return None


class LeaseService:
    def __init__(self, db: Database, runtime: Runtime):
        self.db, self.runtime = db, runtime
        self.book = db.identity.book_id
        require(self.book and db.identity.subject == runtime.scope.subject, "wrong_scope")

    def _same_basis(self, row, task):
        return row["config_fingerprint"] == self.runtime.scope.config_fingerprint and (
            row["snapshot_id"] == task["snapshot_id"]
        )

    def _live(self, c, lease, states=("running", "review"), *, final=False, now=None):
        if lease.book_id != self.book:
            return None
        row = _row(c, self.book, lease.task_id)
        until = _until(row)
        if not until or (now or self.runtime.clock.utc_now()) >= until:
            return None
        task = graph.current(c, self.book, lease.task_id)
        if (
            row["worker"] != lease.worker
            or row["fence"] != lease.fence
            or task["state"] not in states
            or not self._same_basis(row, task)
        ):
            return None
        return task if final or graph.valid(c, task) else None

    def claim(self, task_id: int, worker: str, key: LogicalKey) -> Lease:
        identifier(worker)
        old = self.db.read(lambda c: _row(c, self.book, task_id))
        fence = old["fence"] + 1 if old else 1
        self.runtime.hit(Phase.BEFORE_CLAIM, key, fence)

        def take(c):
            now = self.runtime.clock.utc_now()
            task = graph.current(c, self.book, task_id)
            row = _row(c, self.book, task_id)
            require((row["fence"] + 1 if row else 1) == fence, "another_claim")
            require(not row or self._same_basis(row, task), "changed_basis")
            if task["state"] in ("running", "review"):
                # An active graph node must have a recorded owner to take over.
                require(graph.valid(c, task), "changed_basis")
                until = _until(row)
                require(row and (until is None or now >= until), "already_owned")
            else:
                graph.claim(c, self.book, task_id, now)
            expires = now + timedelta(seconds=90)
            c.execute(
                """INSERT INTO task_leases VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(book_id, task_id) DO UPDATE SET
                   worker=excluded.worker,fence=excluded.fence,expires_utc=excluded.expires_utc""",
                (
                    self.book,
                    task_id,
                    worker,
                    fence,
                    expires.isoformat(),
                    self.runtime.scope.config_fingerprint,
                    task["snapshot_id"],
                ),
            )
            return Lease(self.book, task_id, worker, fence, expires, key)

        lease = self.db.write(take)
        self.runtime.hit(Phase.AFTER_CLAIM, key, fence)
        return lease

    def renew(self, lease: Lease) -> Lease:
        def extend(c):
            now = self.runtime.clock.utc_now()
            require(self._live(c, lease, now=now), "expired_lease")
            expires = now + timedelta(seconds=90)
            c.execute(
                "UPDATE task_leases SET expires_utc=? WHERE book_id=? AND task_id=?",
                (expires.isoformat(), self.book, lease.task_id),
            )
            return replace(lease, until=expires)

        return self.db.write(extend)

    @contextmanager
    def heartbeat(self, lease: Lease, *, every: float = 30):
        """Renew independently of a waiting worker. SQL guards remain authoritative."""
        require(0 < every < 90, "renewal_interval")
        stop = Event()

        def run():
            while not stop.wait(every):
                try:
                    self.renew(lease)
                except Lost:
                    return

        with ThreadPoolExecutor(1, thread_name_prefix="lease") as pool:
            pulse = pool.submit(run)
            try:
                yield lease
            finally:
                stop.set()
                pulse.result()

    def guard(self, lease: Lease, request: Request):
        """U05 checks the very same connection before writing and again before COMMIT."""
        require(
            lease.book_id == request.book_id == self.book and lease.task_id == request.task_id,
            "wrong_task",
        )
        checked = None

        def check(c):
            nonlocal checked
            # The writer may have advanced the book head or parked the parent.
            # Its original basis was checked before writing under BEGIN IMMEDIATE.
            states = (
                ("running", "review", "done", "waiting", "blocked", "ready")
                if checked is c
                else ("running", "review")
            )
            task = self._live(c, lease, states, final=checked is c)
            if not task:
                return False
            if (
                task["run_id"] != request.run_id
                or task["snapshot_id"] != request.expected.snapshot_id
            ):
                return False
            checked = c
            return True

        return check

    def wait(self, lease: Lease, reason: str, resume_when: str | datetime):
        def pause(c):
            require(self._live(c, lease, ("running",)), "expired_lease")
            pause_task = graph.retry if isinstance(resume_when, datetime) else graph.wait
            pause_task(c, self.book, lease.task_id, reason, resume_when)
            c.execute(
                "UPDATE task_leases SET expires_utc=NULL WHERE book_id=? AND task_id=?",
                (self.book, lease.task_id),
            )

        self.db.write(pause)

    def _available(self, c, lease, supersede=None):
        require(self._live(c, lease, ("running",)), "expired_lease")
        previous = _last(c, self.book, lease.task_id)
        if supersede is not None:
            # Only a separately funded, explicitly reconciled timeout can be superseded.
            require(
                _call(previous) == supersede
                and supersede.state == "unknown"
                and supersede.deadline <= self.runtime.clock.utc_now(),
                "unresolved_call",
            )
            return previous
        # An unresolved or partial request is never a fresh call. Complete results
        # only return to running if the graph explicitly authorized a correction.
        require(not previous or previous["state"] in ("rejected", "complete"), "unresolved_call")
        return previous

    def save(self, lease: Lease, result_ref: str):
        """Local result. Model responses must use receive or reconcile."""

        def store(c):
            self._available(c, lease)
            graph.report(c, self.book, lease.task_id, result_ref)

        self.db.write(store)

    def begin(
        self,
        lease: Lease,
        call_id: str,
        input_sha256: str,
        reservation: str,
        deadline: datetime,
        *,
        supersede: Call | None = None,
    ) -> Call:
        identifier(call_id)
        digest(input_sha256)
        identifier(reservation)
        require(deadline.tzinfo is not None and deadline.utcoffset() is not None, "naive_deadline")
        deadline = deadline.astimezone(UTC)

        def prepare(c):
            previous = self._available(c, lease, supersede)
            require(deadline > self.runtime.clock.utc_now(), "elapsed_deadline")
            attempt = previous["attempt"] + 1 if previous else 1
            c.execute(
                """INSERT INTO task_calls(book_id,task_id,attempt,call_id,worker,fence,
                   input_sha256,reservation,deadline_utc,state) VALUES(?,?,?,?,?,?,?,?,?,'unknown')""",
                (
                    self.book,
                    lease.task_id,
                    attempt,
                    call_id,
                    lease.worker,
                    lease.fence,
                    input_sha256,
                    reservation,
                    deadline.isoformat(),
                ),
            )
            return Call(
                self.book, lease.task_id, call_id, attempt, input_sha256, reservation, deadline
            )

        call = self.db.write(prepare)
        self.runtime.hit(Phase.BEFORE_SEND, lease.key, call.attempt)
        require(
            self.db.read(lambda c: self._live(c, lease, ("running",)))
            and self.runtime.clock.utc_now() < deadline,
            "send_expired",
        )
        return call

    def attempt(self, task_id: int, number: int) -> Call | None:
        """The exact attempt to which a follow-up is bound, including after restart."""
        return self.db.read(
            lambda c: _call(
                c.execute(
                    "SELECT * FROM task_calls WHERE book_id=? AND task_id=? AND attempt=?",
                    (self.book, task_id, number),
                ).fetchone()
            )
        )

    def latest(self, task_id: int) -> Call | None:
        """Read one task's last physical attempt without running book-wide recovery."""
        return self.db.read(lambda c: _call(_last(c, self.book, task_id)))

    def sent(self, lease: Lease, call: Call):
        self.runtime.hit(Phase.AFTER_SEND, lease.key, call.attempt)

    def receive(
        self,
        lease: Lease,
        call: Call,
        result_ref: str,
        *,
        complete=True,
        block: tuple[str, str] | None = None,
    ) -> bool:
        """Record the initiating worker's response or retain a late reply only."""
        return self._record(
            lease, call, "complete" if complete else "fragment", result_ref, True, block
        )

    def reconcile(
        self,
        lease: Lease,
        call: Call,
        result_ref: str,
        *,
        complete=True,
        block: tuple[str, str] | None = None,
    ) -> bool:
        """The current owner has independently confirmed the saved provider operation."""
        return self._record(
            lease, call, "complete" if complete else "fragment", result_ref, False, block
        )

    def reject(self, lease: Lease, call: Call):
        """Only a confirmed non-acceptance unlocks another attempt."""
        self._record(lease, call, "rejected", None, False)

    def _record(self, lease, call, state, result_ref, direct, block=None):
        require(block is None or state == "complete", "incomplete_block")
        require(lease.book_id == self.book, "wrong_book")
        require((call.book_id, call.task_id) == (self.book, lease.task_id), "wrong_call")
        if state != "rejected":
            require(isinstance(result_ref, str) and result_ref.strip(), "missing_result")
        args = (self.book, lease.task_id, call.attempt)

        def record(c):
            row = c.execute(
                "SELECT * FROM task_calls WHERE book_id=? AND task_id=? AND attempt=?", args
            ).fetchone()
            require(
                row and row["call_id"] == call.call_id and row["input_sha256"] == call.input_sha256,
                "wrong_call",
            )
            newest = _last(c, self.book, lease.task_id)["attempt"] == call.attempt
            active = newest and self._live(c, lease, ("running",))
            if direct:
                require(
                    row["fence"] == lease.fence and row["worker"] == lease.worker, "wrong_sender"
                )
                timed_out = self.runtime.clock.utc_now() >= datetime.fromisoformat(
                    row["deadline_utc"]
                )
                if not active or timed_out or row["state"] != "unknown":
                    c.execute(
                        "INSERT INTO late_replies VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
                        (*args, result_ref, state == "complete"),
                    )
                    return False
            require(active, "expired_lease")
            require(
                row["state"] == "unknown"
                or (not direct and row["state"] == "fragment" and state == "complete"),
                "already_resolved",
            )
            c.execute(
                "UPDATE task_calls SET state=?,result_ref=? WHERE book_id=? AND task_id=? AND attempt=?",
                (state, result_ref, *args),
            )
            if block is not None:
                # The provider finished, but the payload is not an approved business result.
                graph.block(c, self.book, lease.task_id, *block)
                c.execute(
                    "UPDATE task_leases SET expires_utc=NULL WHERE book_id=? AND task_id=?",
                    args[:2],
                )
            elif state == "complete":
                graph.report(c, self.book, lease.task_id, result_ref)
            return True

        key = lease.key if direct else replace(lease.key, operation="reconcile")
        self.runtime.hit(Phase.BEFORE_RECEIVE, key, call.attempt)
        accepted = self.db.write(record)
        self.runtime.hit(Phase.AFTER_RECEIVE, key, call.attempt)
        return accepted

    def recover(self) -> Recovery:
        """One local view of completed operations, pending effects and restartable tasks."""

        def classify(c):
            receipts = tuple(
                ReceiptRef(*r)
                for r in c.execute(
                    """SELECT operation,request_id,input_sha256,CAST(receipt_id AS TEXT)
                   FROM receipts WHERE book_id=? ORDER BY receipt_id""",
                    (self.book,),
                )
            )
            pending = tuple(
                PendingRef(*r)
                for r in c.execute(
                    """SELECT id,CAST(receipt_id AS TEXT) FROM outbox
                   WHERE book_id=? AND ack IS NULL ORDER BY receipt_id,position""",
                    (self.book,),
                )
            )
            now = self.runtime.clock.utc_now()
            for (run,) in c.execute("SELECT run_id FROM runs WHERE book_id=?", (self.book,)):
                graph.inspect(c, self.book, run, now)
            tasks = []
            for task in c.execute(
                "SELECT * FROM tasks WHERE book_id=? ORDER BY task_id", (self.book,)
            ):
                task_id = task["task_id"]
                action = task["state"]
                reason = task["reason"]
                call = _call(_last(c, self.book, task_id))
                row = _row(c, self.book, task_id)
                until = _until(row)
                if action in ("ready", "running", "review"):
                    if (row and not self._same_basis(row, task)) or not graph.valid(c, task):
                        action, reason = "blocked", "changed_basis"
                    elif action != "ready" and not row:
                        action, reason = "blocked", "missing_lease"
                    elif action != "ready" and until and until > now:
                        action = "busy"
                    elif action == "review":
                        action = "verify"
                    elif call and call.state in ("unknown", "fragment"):
                        action = "reconcile" if call.state == "unknown" else "fragment"
                    else:
                        action = "execute"
                tasks.append(
                    Step(
                        task_id,
                        task["run_id"],
                        action,
                        task["result_ref"],
                        call,
                        reason,
                        task["resume_when"],
                        until,
                    )
                )
            return Recovery(receipts, pending, tuple(tasks))

        return self.db.write(classify)
