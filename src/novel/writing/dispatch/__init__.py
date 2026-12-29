"""J03. One effective W03 choice. Revalidate local authority before every handoff."""

from dataclasses import asdict, dataclass, replace

from novel.core.material import RecordRef
from novel.core.material.model import check, digest
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import DispatchError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph
from novel.writing.decision import ACTIONS, Decision
from novel.writing.questions import lookup

from . import ledger
from .ledger import Grant, Reuse

__all__ = ["Dispatch", "Grant", "Reuse", "Selected", "Verdict", "Finding"]


@dataclass(frozen=True)
class Selected:
    decision: int
    question_id: int | None
    action: str
    task: int | None
    destination: str
    status: str
    reused: bool
    state: str | None
    result_ref: str | None


@dataclass(frozen=True)
class Finding:
    question_id: int
    conclusion: str
    receipt: str


@dataclass(frozen=True)
class Verdict:
    outcome: str
    changed: bool = False
    hard: bool = False
    related: tuple[Finding, ...] = ()


class Dispatch:
    def __init__(self, gateway, batch, authority):
        check(batch.decision is not None, "missing_questions")
        self.gateway = gateway
        self.db = gateway.service.db
        self.batch = batch
        self.authority = authority
        self.req = batch.decision.request
        self.chapter = batch.decision.chapter
        self.ids = (self.req.book_id, self.req.request_id)
        self.db.read(self._original)

    def _original(self, c):
        row = c.execute(
            """SELECT original,packet,writer_packet FROM question_batches
            WHERE book_id=? AND request_id=?""",
            self.ids,
        ).fetchone()
        check(
            row
            and tuple(row) == (self.req.to_bytes(), self.batch.packet, self.batch.writer_packet),
            "wrong_request",
        )

    def _row(self, c):
        return c.execute(
            """SELECT d.*,o.state,o.result_ref FROM writing_decisions d
            LEFT JOIN writing_operations o USING(book_id,task_id)
            WHERE d.book_id=? AND d.request_id=?""",
            self.ids,
        ).fetchone()

    def receipt(self, reply_ref=None):
        row = self.db.read(self._row)
        if row is None:
            return None
        check(reply_ref is None or reply_ref == row["reply_ref"], "conflicting_decision")
        bound = replace(
            self.req, payload={"request": self.req.fingerprint, "packet": row["packet"]}
        )
        return self.gateway.committer.lookup("dispatch", bound)

    def submit(self, lease, *, correction=False, reply_ref=None):
        receipt = self.receipt(reply_ref)
        if receipt:
            return receipt
        if reply_ref is not None:
            call = self.gateway.service.latest(self.req.task_id)
            check(
                call and call.state == "complete" and call.result_ref == reply_ref,
                "conflicting_decision",
            )
        grant = self.db.read(self.authority)
        if grant is None:
            self.invalidate()
            raise ValueError("writing_revoked")
        digest(grant.proof)

        def save(c, current, choice, ref):
            check(reply_ref is None or ref == reply_ref, "conflicting_decision")
            check(self.authority(c) == grant, "writing_revoked")
            return ledger.save(c, current, choice, ref, grant, self.gateway, self.chapter)

        try:
            decision = Decision(self.gateway, self.batch)
            delivery = decision.submit(lease, dict.fromkeys(ACTIONS, save), correction=correction)
        except (ValueError, DispatchError) as exc:
            if str(exc) in ("inactive_decision", "stale"):
                old = self.receipt(reply_ref)
                if old:
                    return old
            if str(exc) in ("writing_revoked", "stale_mapping", "wrong_mapping"):
                self.invalidate()
            raise
        return delivery.receipt

    def invalidate(self):
        def retire(c):
            row = self._row(c)
            ledger.withdraw(c, self.req, row)

        self.db.write(retire)

    def _live(self, c, row):
        req = self.req
        b = req.book_id
        grant = self.authority(c)
        if not grant or grant.proof != row["proof"]:
            return False
        try:
            lookup(c, req, self.batch.packet)
        except ValueError:
            return False
        valid = c.execute(
            """SELECT 1 FROM send_reviews WHERE review_id=? AND book_id=? AND target_task=?
            AND packet=? AND NOT revoked AND decision='可发送'""",
            (row["review_id"], b, req.task_id, row["packet"]),
        ).fetchone()
        if (
            not valid
            or not graph.valid(c, graph.current(c, b, req.payload["writer"]))
            or not graph.valid(c, graph.current(c, b, req.task_id))
        ):
            return False
        if row["task_id"]:
            task = graph.current(c, b, row["task_id"])
            if task["state"] == "stale" or not graph.valid(c, task):
                return False
            if (
                row["reused"]
                and Reuse(row["question_id"], row["action"], row["task_id"], task["result_ref"])
                not in grant.verified
            ):
                return False
        return True

    def current(self):
        def inspect(c):
            row = self._row(c)
            if not row or row["status"] == "stale":
                return None
            if not self._live(c, row):
                ledger.withdraw(c, self.req, row)
                return None
            state, ref = row["state"], row["result_ref"]
            if row["reused"]:
                state, ref = (
                    "obtained",
                    graph.current(c, self.req.book_id, row["task_id"])["result_ref"],
                )
            return Selected(
                row["decision_id"],
                row["question_id"],
                row["action"],
                row["task_id"],
                row["destination"],
                row["status"],
                bool(row["reused"]),
                state,
                ref,
            )

        return self.db.write(inspect)

    def _active(self, c):
        row = self._row(c)
        check(row and row["status"] == "accepted" and not row["reused"], "no_operation")
        check(self._live(c, row), "writing_revoked")
        return row

    def claim(self):
        """Local delivery and readiness are atomic. A timeout can only reclaim the same task."""
        req = self.req
        b = req.book_id
        service = self.gateway.service

        def activate(c):
            row = self._active(c)
            t = row["task_id"]
            if row["state"] == "reserved":
                check(ledger.ack(c, b, t, "ready") == 1, "missing_delivery")
                graph.resume(c, b, t, "operation_ready")
                c.execute(
                    "UPDATE writing_operations SET state='ready' WHERE book_id=? AND task_id=?",
                    (b, t),
                )
            return t

        def begin(c):
            row = self._active(c)
            check(service.guard(lease, replace(req, task_id=t))(c), "lost_execution")
            if row["state"] == "ready":
                c.execute(
                    """UPDATE writing_operations SET state='running',started=?
                  WHERE book_id=? AND task_id=?""",
                    (service.runtime.clock.utc_now().isoformat(), b, t),
                )
                c.execute(
                    """UPDATE question_entries SET disposition='处理中'
                   WHERE book_id=? AND request_id=? AND question_id=?""",
                    (*self.ids, row["question_id"]),
                )

        try:
            t = self.db.write(activate)
            key = LogicalKey(f"{b}.task", req.run_id, "writing", "dispatch", "main", t)
            lease = service.claim(t, "派发", key)
            self.db.write(begin)
            return lease
        except ValueError:
            self.current()
            raise

    def _commit(self, lease, operation, payload, write):
        live = self.current()
        check(live and live.task == lease.task_id and not live.reused, "inactive_operation")
        req = replace(
            self.req, task_id=live.task, request_id=f"{operation}_{live.decision}", payload=payload
        )
        guard = self.gateway.service.guard(lease, req)

        def apply(c, current):
            row = self._active(c)
            write(c, row)
            return Change(
                current, (RecordRef(req.book_id, operation, live.decision, row["revision"]),)
            )

        try:
            return self.gateway.committer.apply(operation, req, guard=guard, write=apply)
        except ValueError:
            self.current()
            raise

    def collect(self, lease, result_ref):
        """Persist an authenticated result digest; never infer support from its existence."""
        digest(result_ref)

        def save(c, row):
            check(row["state"] == "running", "not_running")
            ids = (row["book_id"], row["task_id"])
            graph.report(c, *ids, result_ref)
            c.execute(
                """UPDATE writing_operations SET state='obtained',obtained=?,result_ref=?
                WHERE book_id=? AND task_id=?""",
                (self.gateway.service.runtime.clock.utc_now().isoformat(), result_ref, *ids),
            )

        return self._commit(lease, "writing_result", {"ref": result_ref}, save)

    def finish(self, lease, result_ref, verdict: Verdict):
        """The destination adapter verifies the actual coverage and related receipts first."""
        payload = dict(result=result_ref, verdict=asdict(verdict))
        check(verdict.outcome in {"充分", "部分", "无关", "无命中", "矛盾"}, "unknown_outcome")

        def save(c, row):
            check(
                row["state"] == "obtained" and row["result_ref"] == result_ref, "unverified_result"
            )
            hard = verdict.hard or verdict.outcome == "矛盾"
            used = {row["question_id"]}

            def update(q, state):
                check(
                    c.execute(
                        """UPDATE question_entries SET disposition=?
                    WHERE book_id=? AND request_id=? AND question_id=? AND ordinal IS NOT NULL""",
                        (state, *self.ids, q),
                    ).rowcount
                    == 1,
                    "wrong_question",
                )

            for finding in verdict.related:
                digest(finding.receipt)
                check(
                    finding.question_id not in used
                    and finding.conclusion in ("已解决", "已失效", "待复核"),
                    "invalid_finding",
                )
                hard |= finding.conclusion == "待复核"
                update(finding.question_id, finding.conclusion)
                used.add(finding.question_id)
            if row["question_id"] is not None:
                update(
                    row["question_id"],
                    "待复核" if hard else "已解决" if verdict.outcome == "充分" else "未采用",
                )

            b, t = row["book_id"], row["task_id"]
            graph.approve(c, b, t)
            c.execute(
                "UPDATE writing_operations SET state='done' WHERE book_id=? AND task_id=?", (b, t)
            )
            if hard:
                status = "held"
            elif (
                verdict.changed or verdict.outcome == "充分" or row["destination"] in ("P07", "V02")
            ):
                status = "recheck"
            else:
                packet = c.execute(
                    "SELECT writer_packet FROM question_batches WHERE book_id=? AND request_id=?",
                    self.ids,
                ).fetchone()[0]
                status = ledger.release(
                    c, self.gateway, self.req, self.req.payload["writer"], self.chapter, packet
                )
            c.execute(
                "UPDATE writing_decisions SET status=?,resolution=? WHERE decision_id=?",
                (status, canonical(payload), row["decision_id"]),
            )

        return self._commit(lease, "writing_verdict", payload, save)
