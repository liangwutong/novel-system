"""E04. Check the provisional chapter. Approval never locks the book."""

from novel.core.material import MaterialError, RecordRef, Request
from novel.core.material.model import check
from novel.core.rights import RightsError
from novel.core.runtime import LogicalKey
from novel.storage.commit import Change, Committer
from novel.verify import extract
from novel.workflow import graph

from .external import basis, gap_list, provenance, request, supplements
from .internal import Question, history, scan
from .record import Action, Report, latest, remember, report, requests

__all__ = ["Action", "Overlap", "Question", "Report", "scan"]


class Overlap:
    def __init__(
        self,
        service,
        store,
        snapshot,
        parent,
        checks,
        sources,
        *,
        background,
        receipts=(),
        names=(),
        common=(),
        supplemental=None,
        effective=None,
        locked=(),
    ):
        self.service = service
        self.db = service.db
        self.book = service.book
        check(snapshot.book_id == self.book, "wrong_book")
        self.committer = Committer(self.db, service.runtime)
        self.store = store
        self.snapshot = snapshot
        self.parent = parent
        self.checks = checks
        self.sources = sources
        self.background = background
        self.receipts = receipts
        self.names = names
        self.common = common
        self.supplemental = supplemental
        self.effective = effective or extract.results
        self.locked = locked
        self._latest = self._verified = self._verdicts = None

    def _aggregate(self, c):
        check(graph.head(c, self.book) == self.snapshot, "changed_book")
        return self.effective(c, self.store, self.snapshot, self.parent)

    def _history(self, c):
        actual = history(c, self.store, self.snapshot)
        check(not self.locked or self.locked == actual, "wrong_history")
        self.locked = actual

    def _live(self, c, r):
        try:
            if self._aggregate(c).digest != r.extract or not provenance(
                c, self.book, r.candidate, self.receipts
            ):
                return False
            stamps = {s.stamp for s in r.external.checked}
            stamps.update(s.grant.fingerprint for _, s in r.external.permits)
            if any(
                c.execute(
                    "SELECT 1 FROM revoked_sources WHERE book_id=? AND stamp=?", (self.book, s)
                ).fetchone()
                for s in stamps
            ):
                return False
            return not r.review or r.review == self._review(c, r, self._verdicts)
        except (MaterialError, RightsError, PermissionError):
            return False

    def _current(self, r, *, revision=False):
        recheck = self.checks.current if revision else self.checks.confirm
        return (
            r is self._latest
            and r.external
            and self._req.names == self.names
            and self._req.common == self.common
            and self._req.receipts == self.receipts
            and recheck(r.external, self._req, self.sources, background=self.background)
        )

    def run(self):
        self._latest = self._verified = self._verdicts = None
        aggregate = self.db.read(self._aggregate)
        obj = aggregate.candidate
        plan, clauses = self.db.read(lambda c: basis(c, self.store, self.snapshot))
        self.db.read(self._history)
        internal = scan(
            obj.version, aggregate.changes, history=((v.version, v.changes) for v in self.locked)
        )
        self._req = None
        response = None
        try:
            full = self.db.read(lambda c: provenance(c, self.book, obj, self.receipts))
            self._req = request(self, aggregate, plan, clauses, full)
            saved = self.db.read(lambda c: requests(c, self.book, aggregate))
            extra = supplements(self._req, self.sources, saved)
            for key, addition in (self.supplemental or {}).items():
                for q in addition.local:
                    obj.version.verify(q)
                extra[key] = addition
            response = self.checks.check(
                self._req, self.sources, background=self.background, supplemental=extra
            )
            more = supplements(self._req, self.sources, gap_list(response))
            if more:
                # Persist the original gaps before a second physical attempt.
                pending = report(aggregate, internal, response, self.receipts, self.sources)
                self.db.write(lambda c: remember(c, self.book, pending))
                response = self.checks.check(
                    self._req, self.sources, background=self.background, supplemental=extra | more
                )
        except (RightsError, PermissionError, TimeoutError, ConnectionError):
            pass
        except RuntimeError as error:
            if str(error) not in ("encoder_unavailable", "encoder_timeout"):
                raise
        r = report(aggregate, internal, response, self.receipts, self.sources)
        return self._record(aggregate, r)

    def _review(self, c, r, verdicts):
        n, decisions = verdicts(c, self.snapshot, self.parent, r.extract, r.questions)
        check(
            type(n) is int and n > 0 and decisions == {q.id: "通过" for q in r.questions},
            "unresolved_overlap",
        )
        row = c.execute(
            """SELECT 1 FROM receipts WHERE book_id=? AND receipt_id=? AND operation='candidate_review'
            AND expected=? AND actual=?""",
            (self.book, n, self.snapshot.snapshot_id, self.snapshot.snapshot_id),
        ).fetchone()
        check(row, "unbound_review")
        return n

    def resolve(self, r, verdicts):
        check(r.status == "verify" and self._current(r) and callable(verdicts), "no_pending_review")
        n = self.db.read(lambda c: self._review(c, r, verdicts))
        aggregate = self.db.read(self._aggregate)
        check(aggregate.digest == r.extract, "changed_candidate")
        self._verdicts = verdicts
        return self._record(
            aggregate,
            report(aggregate, r.internal, r.external, self.receipts, self.sources, review=n),
        )

    def _receipt(self, c, r):
        obj = r.candidate
        original = c.execute(
            "SELECT comparison_task FROM candidate_handoffs WHERE book_id=? AND writer=?",
            (self.book, obj.writer),
        ).fetchone()
        check(original, "missing_candidate")
        suffix = "" if original[0] == obj.comparison_task else f"_{obj.comparison_task}"
        return Request(
            self.book,
            "planning",
            obj.comparison_task,
            f"重合{obj.writer}{suffix}",
            self.snapshot,
            dict(digest=r.digest),
            branch=obj.branch,
        )

    def _record(self, aggregate, r):
        self._verified = None
        self._latest = r
        if r.passed:
            selected = self.db.read(
                lambda c: graph.current(c, self.book, r.candidate.comparison_task)["result_ref"]
            )
            if (
                (selected and selected != r.digest)
                or not self._current(r)
                or not self.db.read(lambda c: self._live(c, r))
            ):
                r = report(
                    aggregate, r.internal, r.external, self.receipts, self.sources, hold=True
                )
            else:
                req = self.db.read(lambda c: self._receipt(c, r))
                if not self.committer.lookup("candidate_overlap", req):
                    key = LogicalKey(
                        f"{self.book}.task", "planning", "root", "C08", "main", req.task_id
                    )
                    lease = self.service.claim(req.task_id, "核对", key)

                    def end(c, current):
                        check(self._live(c, r), "changed_overlap")
                        remember(c, self.book, r)
                        graph.report(c, self.book, req.task_id, r.digest)
                        graph.approve(c, self.book, req.task_id)
                        return Change(
                            current,
                            (
                                RecordRef(
                                    self.book, "重合", r.candidate.writer, r.candidate.revision
                                ),
                            ),
                        )

                    self.committer.apply(
                        "candidate_overlap", req, guard=self.service.guard(lease, req), write=end
                    )
                    return r
        self.db.write(lambda c: remember(c, self.book, r))
        self._latest = r
        return r

    def confirm(self, r):
        return self._confirm(r, revision=False)

    def confirm_revision(self, r):
        """Only E04's part of an E05 decision. No release or approval receipt."""
        return self._confirm(r, revision=True)

    def _confirm(self, r, *, revision):
        self._verified = None
        eligible = r.status in ("rewrite", "verify") if revision else r.passed
        if not eligible or not self._current(r, revision=revision):
            return False
        self._verified = r
        fence = self.fence_revision if revision else self.fence
        if not self.db.read(lambda c: fence(c, r)):
            self._verified = None
            return False
        return True

    def _bound(self, c, r):
        if r is not self._verified or not self._live(c, r):
            return False
        row = latest(c, self.book, r.candidate.writer)
        return bool(
            row
            and row["digest"] == r.digest
            and row["evidence"] == r.evidence
            and row["task_id"] == r.candidate.comparison_task
            and row["status"] == r.status
        )

    def fence_revision(self, c, r):
        if r.status not in ("rewrite", "verify") or not self._bound(c, r):
            return False
        task = graph.current(c, self.book, r.candidate.comparison_task)
        return task["state"] == "ready" and graph.valid(c, task)

    def fence(self, c, r):
        if not r.passed or not self._bound(c, r):
            return False
        req = self._receipt(c, r)
        task = graph.current(c, self.book, req.task_id)
        return bool(
            task["state"] == "done"
            and task["result_ref"] == r.digest
            and c.execute(
                """SELECT 1 FROM receipts WHERE book_id=? AND operation='candidate_overlap'
                AND request_id=? AND input_sha256=? AND task_id=? AND actual=?""",
                (
                    self.book,
                    req.request_id,
                    req.fingerprint,
                    req.task_id,
                    self.snapshot.snapshot_id,
                ),
            ).fetchone()
        )
