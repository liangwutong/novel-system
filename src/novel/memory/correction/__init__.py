"""N07. Adjudicate a locked record once, publish only the derived revision."""

from dataclasses import asdict

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from . import ledger, protocol
from .evidence import evidence_id, prepare, referrals
from .model import Case, Doubt, Effect

__all__ = ["Correction", "Case", "Doubt", "Effect", "prepare", "referrals"]


class Correction:
    def __init__(self, gateway, store, receiver, case, *, profile=None):
        self.gateway, self.store, self.receiver, self.case = gateway, store, receiver, case
        self.service = gateway.service
        self.db, self.book = self.service.db, self.service.book
        self.profile = profile
        check(case.snapshot.book_id == self.book and receiver.role == "V03", "wrong_memory_review")

    def _read(self, c):
        case = self.case
        r = ledger.row(c, case)
        if r and r["effect"]:
            return r
        check(prepare(c, self.store, case.snapshot, case.doubt) == case, "changed_correction_scope")
        if not r:
            check(
                not c.execute(
                    "SELECT 1 FROM memory_reviews WHERE book_id=? AND evidence=? AND effect IS NOT NULL",
                    (self.book, evidence_id(case)),
                ).fetchone(),
                "no_new_evidence",
            )
        return r

    def _job(self, n):
        case = self.case
        key = ledger.KEY
        req = Request(self.book, "planning", n, f"记忆复核{n}", case.snapshot, dict(scope=case.key))
        schema = ReplySchema(key, protocol.Answer, route=self.gateway.route_for(key, self.profile))
        return Job(
            req,
            schema,
            protocol.blocks(case),
            self.receiver,
            "review",
            "定稿复核",
            case.snapshot.last_chapter,
            case.pages[-1].moment or 0,
            chapter=case.snapshot.last_chapter,
            profile=self.profile,
        )

    def schedule(self):
        r = self.db.read(self._read)
        if not r:
            n = self.db.read(
                lambda c: c.execute(
                    "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
                ).fetchone()[0]
            )
            job = self._job(n)
            packet = self.gateway.prepare(job).frozen.fingerprint
            case = self.case

            def reserve(c):
                if ledger.row(c, case):
                    return
                check(
                    graph.head(c, self.book) == case.snapshot
                    and not c.execute(
                        "SELECT 1 FROM delivery_freezes WHERE book_id=?", (self.book,)
                    ).fetchone(),
                    "stale_correction",
                )
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            n,
                            "check",
                            case.snapshot.snapshot_id,
                            "核对定稿",
                            "V03",
                            chapter=case.snapshot.last_chapter,
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO memory_reviews VALUES(?,?,?,?,?,?,NULL,NULL)",
                    (
                        self.book,
                        case.key,
                        n,
                        canonical(asdict(case.doubt)),
                        packet,
                        evidence_id(case),
                    ),
                )

            self.db.write(reserve)
            r = self.db.read(lambda c: ledger.row(c, case))
        return "done" if r["effect"] else "V03"

    def job(self):
        r = self.db.read(self._read)
        check(r and not r["effect"], "no_pending_correction")
        return self._job(r["task_id"])

    def execute(self):
        r = self.db.read(self._read)
        check(r, "no_pending_correction")
        if not r["effect"]:

            def claim(n):
                return self.service.claim(
                    n,
                    "核对定稿",
                    LogicalKey(f"{self.book}.task", "planning", "root", "V03", "main", n),
                )

            def verify(value):
                try:
                    protocol.validate(self.case, value)
                except ValueError:
                    return False
                return True

            def save(c, current, accepted, ref):
                check(
                    not c.execute(
                        "SELECT 1 FROM delivery_freezes WHERE book_id=?", (self.book,)
                    ).fetchone(),
                    "stale_correction",
                )
                return ledger.publish(c, current, self.case, accepted.value, ref)

            submit(
                self.gateway,
                self._job(r["task_id"]),
                claim,
                expected=r["packet"],
                check=verify,
                write=save,
            )
        return self.result()

    def result(self):
        result = self.db.read(lambda c: ledger.result(c, self.case))
        check(result, "no_correction_result")
        return result
