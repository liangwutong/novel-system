"""G02 roots share a sealed G01 workspace. Only U05 receipts select final responses."""

from dataclasses import asdict, replace
from functools import partial

from novel.core.material import RecordRef, Request
from novel.core.rights.policy import fingerprint, require
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import Accepted
from novel.gateway.tools import expansion
from novel.storage.commit import Change
from novel.workflow import graph


class Work:
    def __init__(self, gateway, host="L03"):
        require(host in ("L02", "L03"), "invalid_host")
        self.host = host
        self.gateway = gateway
        self.service = gateway.service
        self.db = self.service.db
        self.book = self.service.book
        self.head = gateway.committer.current()
        require(
            self.head
            and self.book.startswith("annotation_")
            and self.db.read(
                lambda c: (
                    graph.current(c, self.book, 1)["state"] == "done"
                    and c.execute(
                        "SELECT 1 FROM receipts WHERE book_id=? AND operation='scene_cover' AND task_id=1",
                        (self.book,),
                    ).fetchone()
                )
            ),
            "incomplete_scenes",
        )

    def request(self, pin, step, payload):
        ident = fingerprint([self.head.snapshot_id, pin, step])
        task = (1 << 60) + int(ident[:15], 16)
        return Request(
            self.book, self.host + "_" + pin, task, step + "_" + ident, self.head, payload
        )

    def _register(self, req, scope):
        def add(c):
            require(graph.head(c, self.book) == self.head, "changed_edition")
            if not c.execute(
                "SELECT 1 FROM runs WHERE book_id=? AND run_id=?", (self.book, req.run_id)
            ).fetchone():
                graph.create(c, self.book, req.run_id, self.head.snapshot_id)
            prior = c.execute(
                "SELECT run_id,scope,state FROM tasks WHERE book_id=? AND task_id=?",
                (self.book, req.task_id),
            ).fetchone()
            if prior:
                require(
                    prior["run_id"] == req.run_id and prior["scope"] == scope,
                    "changed_verification",
                )
                return prior["state"] == "done"
            task = graph.Task(req.task_id, "check", self.head.snapshot_id, scope, self.host)
            graph.add(c, self.book, req.run_id, (task,))
            return False

        return self.db.write(add)

    def _claim(self, task):
        key = LogicalKey(f"{self.book}.task", self.host, "source", "verify", "main", task)
        return self.service.claim(task, "原作复核", key)

    def send(self, job, check):
        packet = self.gateway.prepare(job)
        req = job.request

        def save(c, head, answer, ref):
            return Change(head, (RecordRef(self.book, "核验回包", req.task_id, 1),))

        if not self._register(req, packet.frozen.fingerprint):
            submit(
                self.gateway,
                job,
                self._claim,
                expected=packet.frozen.fingerprint,
                check=check,
                write=save,
            )
        selected = self.db.read(lambda c: graph.current(c, self.book, req.task_id))
        call = self.service.latest(req.task_id)
        require(selected["state"] == "done" and call and call.state == "complete", "not_verified")
        saved = journal.load(self.db, call)
        require(
            saved
            and saved.key == job.schema.key
            and saved.status == "accepted"
            and saved.result_ref == selected["result_ref"],
            "invalid_review_journal",
        )
        accepted = job.schema.receive(packet.compiled, saved.result.reply, check=check)
        require(isinstance(accepted, Accepted), "invalid_review_reply")
        return accepted.value

    def expand(self, pin, receiver, visible, bounds, lengths, missing, spent, *, allow, profile):
        """One B03 gate for both L02 and L03. Replaying it never refreshes the two-read allowance."""
        prior = visible
        while True:
            allow(bounds)
            options = dict(visible=visible, bounds=bounds, lengths=lengths, round_no=spent + 1)
            req = self.request(
                pin,
                f"expand{spent}_{fingerprint(missing)[:8]}",
                {"window": asdict(visible), "missing": missing},
            )
            job = expansion.job(
                self.gateway,
                req,
                replace(receiver, role="B03"),
                host=self.host,
                missing=missing,
                profile=profile,
                **options,
            )
            decision = self.send(job, partial(expansion.check, **options))
            if isinstance(decision, expansion.Decline):
                return visible, spent, "returned"
            new = expansion.expand(decision, **options)
            if new is None:
                return visible, spent, "insufficient" if visible == prior or missing else ""
            visible = new
            spent += 1
            missing = tuple(n for n in missing if not visible.first <= n <= visible.last)

    def withdraw(self, mention, affected):
        req = self.request(
            fingerprint(["withdraw", mention]),
            "withdraw",
            {"mention": mention, "affected": affected},
        )
        if not self._register(req, req.fingerprint):

            def mark(c, head):
                graph.report(c, self.book, req.task_id, req.fingerprint)
                graph.approve(c, self.book, req.task_id)
                return Change(head, tuple(RecordRef(self.book, kind, n, 1) for kind, n in affected))

            self.gateway.committer.apply(
                "withdraw_identity",
                req,
                guard=self.service.guard(self._claim(req.task_id), req),
                write=mark,
            )
