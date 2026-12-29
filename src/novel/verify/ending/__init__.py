"""F04 runs only after V02, originality clearance and the exact chapter heading."""

from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning import ending
from novel.prompts import RoundKey
from novel.storage.commit import Change
from novel.workflow import graph

from . import judgment, ledger, protocol
from .ledger import Verdict, focused, inspect

__all__ = ["Terminal", "Verdict"]


class Terminal:
    def __init__(self, gateway, receiver, comparison, report, title, *, profile=None):
        self.gateway, self.receiver, self.profile = gateway, receiver, profile
        self.comparison, self.report, self.title = comparison, report, title
        self.snapshot, self.store = comparison.snapshot, comparison.store
        self.service = gateway.service
        self.db, self.book = self.service.db, self.service.book
        check(
            comparison.db is self.db
            and self.book == self.snapshot.book_id
            and comparison.parent == report.candidate.parent
            and receiver.role == "F04",
            "terminal_scope",
        )

    def _read(self, c):
        return inspect(c, self)

    def _current(self):
        check(self.report.passed and self.comparison.confirm(self.report), "terminal_comparison")
        return self.db.read(self._read)

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", "planning", "root", "F04", "main", task)
        return self.service.claim(task, "终章核验", key)

    def _job(self, state, n):
        p, draft = state.packet, state.candidate
        key = RoundKey("F04")
        schema = ReplySchema(key, protocol.CASES, route=self.gateway.route_for(key, self.profile))
        req = Request(
            self.book,
            "planning",
            n,
            f"终核{n}",
            self.snapshot,
            dict(basis=state.basis, permit=p.permit.digest),
            branch=draft.branch,
        )
        return Job(
            req,
            schema,
            p.blocks,
            self.receiver,
            "review",
            p.viewpoint,
            self.snapshot.last_chapter,
            p.moment,
            chapter=draft.chapter,
            scene=draft.manifest["scene"],
            profile=self.profile,
        )

    def _enroll(self, state, *, supplement=False):
        basis = state.basis
        if supplement:
            check(
                state.verdict and state.verdict.receipt and state.verdict.status == "evidence",
                "no_evidence_request",
            )
            state = focused(state)
        b = self.book
        n = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)
            ).fetchone()[0]
        )
        pin = self.gateway.prepare(self._job(state, n)).frozen.fingerprint
        draft = state.candidate

        def save(c):
            live = self._read(c)
            if live.row and live.basis == state.basis:
                return
            check(live.basis == basis, "changed_terminal")
            if supplement:
                check(
                    c.execute(
                        "SELECT count(*) FROM terminal_reviews WHERE book_id=? AND writer=?",
                        (b, draft.writer),
                    ).fetchone()[0]
                    == 1,
                    "already_supplemented",
                )
            s = self.snapshot.snapshot_id
            graph.add(
                c,
                b,
                "planning",
                (
                    graph.Task(n, "check", s, "独立核读终章", "F04", chapter=draft.chapter),
                    graph.Task(n + 1, "check", s, "确认终章处置", "F04", chapter=draft.chapter),
                ),
                (graph.Edge(n + 1, n),),
            )
            c.execute(
                """INSERT INTO terminal_reviews(book_id,writer,task_id,permit,basis,packet)
                      VALUES(?,?,?,?,?,?)""",
                (b, draft.writer, n, state.packet.permit.digest, state.basis, pin),
            )

        self.db.write(save)
        return "F04"

    def schedule(self):
        # After a replan the withdrawn permit can never be used to regenerate a positive decision.
        if self.withdrawal():
            return "replan"
        state = self._current()
        if not state.row:
            return self._enroll(state)
        if state.verdict:
            if not state.verdict.receipt:
                return "seal"
            if state.repeated and state.verdict.status == "evidence":
                return "awaiting_evidence"
            return state.verdict.status
        if state.row["state"] == "blocked" and state.row["resume_when"] != "repair":
            return "paused"
        return "F04"

    def withdrawal(self):
        return self.db.read(lambda c: ledger.withdrawal(c, self))

    def supplement(self):
        """Reread exactly the requested evidence once. Further gaps stay unresolved."""
        return self._enroll(self._current(), supplement=True)

    def packet(self):
        return self._current().packet

    def job(self):
        state = self._current()
        check(state.row and not state.verdict, "no_terminal_job")
        return self._job(state, state.row["task_id"])

    def execute(self):
        state = self._current()
        check(state.row, "no_terminal_job")
        if not state.verdict:
            job = self._job(state, state.row["task_id"])

            def valid(value):
                try:
                    judgment.assess(state.packet, value)
                except ValueError:
                    return False
                return True

            def save(c, current, accepted, ref):
                live = self._read(c)
                check(
                    live.basis == state.basis and live.row["packet"] == state.row["packet"],
                    "changed_terminal",
                )
                return Change(current, (RecordRef(self.book, "终审回复", job.request.task_id, 1),))

            submit(
                self.gateway,
                job,
                self._claim,
                expected=state.row["packet"],
                check=valid,
                write=save,
            )
            state = self._current()
        if state.verdict.receipt:
            return state.verdict
        req = state.seal(self.snapshot)
        verdict = state.verdict

        def seal(c, current):
            live = self._read(c)
            check(live.verdict == verdict and live.seal(current) == req, "changed_terminal")
            graph.report(c, self.book, req.task_id, verdict.digest)
            graph.approve(c, self.book, req.task_id)
            c.execute(
                """UPDATE terminal_reviews SET decision=?, digest=?
                    WHERE book_id=? AND task_id=?""",
                (verdict.status, verdict.digest, self.book, state.row["task_id"]),
            )
            if verdict.status == "replan":
                ending.revoke(c, current, verdict.permit)
            return Change(current, (RecordRef(self.book, "终审裁定", req.task_id, 1),))

        receipt = self.gateway.committer.apply(
            "terminal_review",
            req,
            guard=self.service.guard(self._claim(req.task_id), req),
            write=seal,
        )
        return replace(verdict, receipt=int(receipt.receipt_id))

    def fence(self, c):
        """Call after a live comparison.confirm, on the same book transaction used for the next action."""
        result = self._read(c).verdict
        check(result and result.receipt, "uncommitted_terminal")
        return result

    def result(self):
        check(self.comparison.confirm(self.report), "terminal_comparison")
        return self.db.read(self.fence)
