"""E11. The model adjudicates each commission. Only the commit service freezes a book."""

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch.structured import submit
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import jobs, ledger, manifest, protocol
from .originality import compare


class FinalCheck:
    def __init__(self, gateway, receiver, comparison, snapshot, *, profile=None):
        self.gateway, self.receiver, self.profile = gateway, receiver, profile
        self.snapshot, self.comparison, self.store = snapshot, comparison, comparison.store
        self.service, self.committer = gateway.service, gateway.committer
        self.db, self.book = self.service.db, self.service.book
        check(
            receiver.role == "F05" and snapshot.book_id == self.book and self.db is comparison.db,
            "wrong_delivery_scope",
        )

    def _claim(self, n):
        key = LogicalKey(f"{self.book}.task", "planning", "root", "F05", "main", n)
        return self.service.claim(n, "整书核验", key)

    def _state(self, c):
        doc = manifest.read(c, self.store, self.snapshot)
        return doc, ledger.latest(c, doc)

    def _edition(self, c):
        if not c.execute("SELECT 1 FROM delivery_freezes WHERE book_id=?", (self.book,)).fetchone():
            return None
        return ledger.frozen(c, self.committer, manifest.read(c, self.store, self.snapshot))

    def _start(self, doc, previous=None):
        turn = 2 if previous else 1
        if previous:
            check(previous.status == "evidence" and previous.turn == 1, "no_pending_reread")
        b = self.book
        n = self.db.read(
            lambda c: c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)
            ).fetchone()[0]
        )
        job = jobs.build(self, doc, n, turn, previous.answer if previous else None)
        pin = self.gateway.prepare(job).frozen.fingerprint

        def save(c):
            current, last = self._state(c)
            check(current.basis == doc.basis, "changed_catalog")
            if last and last.turn == turn:
                return
            check(previous == last and not self._edition(c), "changed_read")
            graph.add(
                c,
                b,
                "planning",
                (
                    graph.Task(
                        n,
                        "check",
                        self.snapshot.snapshot_id,
                        "核对整书委托",
                        "F05",
                        chapter=self.snapshot.last_chapter,
                    ),
                ),
                (graph.Edge(doc.root, n),),
            )
            c.execute(
                "INSERT INTO delivery_reads VALUES(?,?,?,?,?,?)",
                (b, doc.basis, turn, n, doc.manifest, pin),
            )

        self.db.write(save)
        return "F05"

    def schedule(self):
        if self.db.read(self._edition):
            return "frozen"
        doc, decision = self.db.read(self._state)
        return decision.status if decision else self._start(doc)

    def decision(self):
        _, last = self.db.read(self._state)
        check(last and last.answer, "missing_decision")
        return last.answer

    def reread(self):
        doc, last = self.db.read(self._state)
        check(last, "no_pending_reread")
        return self._start(doc, last)

    def _job(self, doc, d):
        check(d and d.status == "F05", "no_pending_read")
        previous = None
        if d.turn == 2:
            previous = self.db.read(lambda c: ledger.latest(c, doc, through=1)).answer
        return jobs.build(self, doc, d.task, d.turn, previous)

    def job(self):
        return self._job(*self.db.read(self._state))

    def execute(self):
        doc, last = self.db.read(self._state)
        job = self._job(doc, last)

        def valid(answer):
            try:
                protocol.assess(doc, answer)
            except ValueError:
                return False
            return True

        def save(c, s, accepted, ref):
            live = manifest.read(c, self.store, s)
            check(live.basis == doc.basis, "changed_catalog")
            return Change(s, (RecordRef(self.book, "整书核验", last.task, 1),))

        submit(self.gateway, job, self._claim, expected=last.packet, check=valid, write=save)
        return self.db.read(self._state)[1].status

    def freeze(self):
        saved = self.db.read(self._edition)
        if saved:
            return saved
        doc, last = self.db.read(self._state)
        check(last and last.status == "satisfied", "unresolved_book")
        proof = compare(doc, self.comparison)
        req = ledger.approval(doc, last, proof.summary)
        b, n = self.book, req.task_id

        def seal(c, s):
            live, verified = self._state(c)
            check(
                live.basis == doc.basis and last == verified and proof.fence(c),
                "changed_approval",
            )
            graph.report(c, b, n, req.fingerprint)
            graph.approve(c, b, n)
            graph.seal(c, b, (n, last.task))
            successor = c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)
            ).fetchone()[0]
            graph.add(
                c,
                b,
                "planning",
                (graph.Task(successor, "check", s.snapshot_id, "交付整书", "export"),),
            )
            c.execute(
                """INSERT INTO delivery_freezes
                (book_id,basis,turn,approval,comparison,request_id,successor) VALUES(?,?,?,?,?,?,?)""",
                (
                    b,
                    doc.basis,
                    last.turn,
                    req.fingerprint,
                    canonical(proof.summary),
                    req.request_id,
                    successor,
                ),
            )
            return Change(s, (RecordRef(b, "冻结清单", n, 1),), successors=(successor,))

        self.committer.apply(
            "freeze", req, guard=self.service.guard(self._claim(n), req), write=seal
        )
        return self.db.read(self._edition)
