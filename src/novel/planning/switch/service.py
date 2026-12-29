"""Independent P02 review, local joint trial and C08. Only adopt() may switch the head."""

from dataclasses import asdict

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import Job, journal
from novel.gateway.dispatch.structured import submit
from novel.gateway.schema import ReplySchema
from novel.planning.comparison import Comparison
from novel.prompts import RoundKey
from novel.prompts.routes import alternate, independent, primary
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger, review, trial

_KEY = RoundKey("P02", "replacement")
_SOURCE = RoundKey("F01")


class Switch:
    def __init__(
        self, gateway, store, receiver, case, draft, *, comparison, profile=None, terms=None
    ):
        self.gateway, self.store, self.receiver = gateway, store, receiver
        self.case, self.draft = case, draft
        self.comparison, self.profile, self.terms = comparison, profile, terms
        self.service = gateway.service
        self.book, self.db = self.service.book, self.service.db
        check(self.book == case.snapshot.book_id and receiver.role == "P02", "wrong_switch_scope")

    def _row(self, c):
        row = c.execute(
            "SELECT * FROM switch_reviews WHERE book_id=? AND scope=?", (self.book, self.case.key)
        ).fetchone()
        check(not row or row["draft"] == self.draft.basis, "changed_replan_turn")
        return row

    def _stage(self, c):
        check(graph.head(c, self.book) == self.case.snapshot, "stale_switch")
        check(
            not c.execute(
                "SELECT 1 FROM chapter_impacts WHERE book_id=? AND chapter=?",
                (self.book, self.case.snapshot.last_chapter + 1),
            ).fetchone(),
            "recheck_revised_dependencies",
        )
        root = graph.current(c, self.book, self.case.root)
        check(root["state"] in ("ready", "blocked") and graph.valid(c, root), "inactive_replan")
        staged = trial.stage(c, self.store, self.case, self.draft)
        # restore() in stage has authenticated the selected F01 dispatch.
        model = c.execute(
            """SELECT json_extract(d.metadata,'$.model') FROM dispatch_replies d
            JOIN tasks USING(book_id,task_id,result_ref) WHERE book_id=? AND task_id=?""",
            (self.book, self.draft.task),
        ).fetchone()[0]
        source = next(
            (r.provider for r in (primary(_SOURCE), alternate(_SOURCE)) if r and r.model == model),
            None,
        )
        check(independent(_KEY, source, self.receiver.provider), "dependent_review")
        return staged

    def _job(self, n, staged):
        case = self.case
        check(n != self.draft.task, "dependent_review")
        s = case.snapshot
        req = Request(self.book, "planning", n, f"替代复核{n}", s, dict(stage=staged.digest))
        route = self.gateway.route_for(_KEY, self.profile)
        check(route.provider == self.receiver.provider, "wrong_review_route")
        info = dict(
            待查=staged.follow,
            禁用路线=staged.disabled,
            已锁字数=staged.problem.locked,
            状态="行动与承接已核，联合可行性在批准前另核",
        )
        return Job(
            req,
            ReplySchema(_KEY, review.Review, route=route),
            review.blocks(case, self.draft, info),
            self.receiver,
            "planning",
            "替代核验",
            s.last_chapter,
            case.moment,
            chapter=s.last_chapter + 1,
            step=1,
            profile=self.profile,
        )

    def schedule(self):
        row = self.db.read(self._row)
        if not row:
            n, staged = self.db.read(lambda c: (ledger.next_id(c, self.book), self._stage(c)))
            stamp = self.gateway.prepare(self._job(n, staged)).frozen.fingerprint

            def save(c):
                if self._row(c):
                    return
                s = self.case.snapshot
                check(graph.head(c, self.book) == s, "stale_switch")
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            n, "plan", s.snapshot_id, "替代核验", "P02", chapter=s.last_chapter + 1
                        ),
                    ),
                )
                c.execute(
                    "INSERT INTO switch_reviews VALUES(?,?,?,?,?,NULL,NULL)",
                    (self.book, self.case.key, self.draft.basis, n, stamp),
                )

            self.db.write(save)
            row = self.db.read(self._row)
        if row["selected"]:
            return "approval" if row["publish"] else "rejected"
        return "P02"

    def job(self):
        row = self.db.read(self._row)
        check(row and not row["selected"], "no_switch_turn")
        return self._job(row["task_id"], self.db.read(self._stage))

    def _claim(self, n):
        return self.service.claim(
            n, "替代核验", LogicalKey(f"{self.book}.task", "planning", "root", "switch", "main", n)
        )

    def _selected(self, c):
        row = self._row(c)
        check(row and row["selected"], "missing_switch_review")
        task = graph.current(c, self.book, row["task_id"])
        ref = task["result_ref"]
        raw = journal.selected(c, self.book, row["task_id"], ref, _KEY)
        answer = review.Review.model_validate_json(raw, strict=True)
        approved = review.validate(self.case, self.draft, answer)
        check(
            task["state"] == "done"
            and task["snapshot_id"] == self.case.snapshot.snapshot_id
            and fingerprint([row["packet"], ref, answer.model_dump()]) == row["selected"]
            and approved == bool(row["publish"]),
            "changed_switch_review",
        )
        return row

    def execute(self):
        row = self.db.read(self._row)
        check(row, "no_switch_turn")
        if row["selected"]:
            return bool(self.db.read(self._selected)["publish"])
        job = self.job()

        def valid(value):
            try:
                review.validate(self.case, self.draft, value)
                return True
            except ValueError:
                return False

        def save(c, head, accepted, ref):
            check(
                head == self.case.snapshot and tuple(self._row(c)) == tuple(row),
                "changed_switch_review",
            )
            selected = fingerprint([row["packet"], ref, accepted.value.model_dump()])
            publish = None
            if review.validate(self.case, self.draft, accepted.value):
                publish = ledger.next_id(c, self.book)
                graph.add(
                    c,
                    self.book,
                    "planning",
                    (
                        graph.Task(
                            publish,
                            "check",
                            head.snapshot_id,
                            "替代采纳",
                            "switch",
                            chapter=head.last_chapter + 1,
                        ),
                    ),
                )
            c.execute(
                "UPDATE switch_reviews SET selected=?,publish=? WHERE book_id=? AND task_id=?",
                (selected, publish, self.book, row["task_id"]),
            )
            return Change(
                head,
                (RecordRef(self.book, "替代复核", row["task_id"], head.plan),),
                successors=(publish,) if publish else (),
            )

        submit(self.gateway, job, self._claim, expected=row["packet"], check=valid, write=save)
        return bool(self.db.read(self._selected)["publish"])

    def adopt(self):
        row = self.db.read(self._selected)
        check(row["publish"], "switch_not_approved")
        req = ledger.request(self.case, self.draft, row["publish"])
        committer = self.gateway.committer
        if prior := committer.lookup("replan", req):
            return prior
        staged = self.db.read(self._stage)
        job = self._job(row["task_id"], staged)
        packet = self.gateway.prepare(job)
        check(packet.frozen.fingerprint == row["packet"], "changed_switch_packet")
        proof = trial.solve(staged, self.terms)
        port = self.comparison
        check(isinstance(port, Comparison), "comparison_required")
        owner = self.db.identity.subject
        check(
            all(x.selection.grant.subject == owner for x in port.sources)
            and all(r.use.subject == owner for r in port.receipts),
            "comparison_subject",
        )
        evidence = review.material(self.case, self.draft)
        result = port.check(evidence)
        check(
            result.passed
            and result.scope == evidence.scope
            and result.mode == "plan"
            and result.candidate == evidence.candidate
            and port.confirm(evidence, result),
            "comparison_unconfirmed",
        )
        audit = dict(
            joint=proof,
            follow=staged.follow,
            review=row["selected"],
            candidate=evidence.candidate,
            source=result.key,
            checked=[asdict(x) for x in result.checked],
            book=staged.book.graph.version,
            volume=staged.volume.graph.version,
        )
        valid = self.service.guard(self._claim(row["publish"]), req)

        def guard(c):
            self.gateway.authority.confirm(job.request, packet.compiled, packet.permissions)
            return valid(c) and port.fence(c, evidence, result)

        def save(c, head):
            check(tuple(self._selected(c)) == tuple(row), "changed_switch_review")
            trial.verify(c, self._stage(c), proof, self.terms)
            return ledger.publish(c, head, self.case, self.draft, req, audit)

        return committer.apply("replan", req, guard=guard, write=save)
