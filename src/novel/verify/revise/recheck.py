"""Each replacement has its own extraction, assessment and originality check."""

from novel.core.material.model import check
from novel.verify import review


class Recheck:
    def __init__(self, extraction, audit, comparison):
        self.extraction = extraction
        self.audit = audit
        self.comparison = comparison
        check(
            all(
                w.db is extraction.db
                and w.snapshot == extraction.snapshot
                and w.parent == extraction.parent
                for w in (audit, comparison)
            )
            and comparison.effective is review.assessed,
            "wrong_revision_scope",
        )

    def next(self):
        for slot, worker in (("V01", self.extraction), ("V02", self.audit)):
            pending = worker.schedule()
            if pending:
                return slot, pending[0]
        status = self.audit.result().status
        return ("C08", 1) if status in ("revision", "passed") else (status, 0)

    def execute(self):
        slot, n = self.next()
        if slot == "V01":
            return self.extraction.execute(n)
        if slot == "V02":
            return self.audit.execute(n)
        check(slot == "C08", "unsettled_review")
        report = self.comparison.run()
        if report.status == "verify" and self.audit.result().passed:
            return self.comparison.resolve(report, review.overlap_verdicts(self.audit.store))
        return report
