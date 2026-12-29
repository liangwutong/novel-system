"""E04 + E03. Only the V02 receipt for the same, fully checked question set can clear a replay."""

import pytest

from novel.planning import ending
from tests import test_candidate_overlap as compare
from tests import test_review_flow as flow
from tests.test_candidate_overlap import approved as approved
from tests.test_candidate_overlap import assigned as assigned
from tests.test_candidate_overlap import base as base
from tests.test_candidate_overlap import comparison_for as comparison_for
from tests.test_candidate_overlap import end as end
from tests.test_candidate_overlap import fixture as fixture
from tests.test_candidate_overlap import library as library
from tests.test_candidate_overlap import opened as opened
from tests.test_candidate_overlap import planned as planned
from tests.test_candidate_overlap import ready as ready
from tests.test_candidate_overlap import released as released
from tests.test_candidate_overlap import source as source

pytestmark = pytest.mark.offline


def test_case_E03_clear_by_actual_review_and_recheck_terminal_permit(approved, library):
    from novel.verify import overlap, review

    _, (_, svc, store, _), snapshot, plan = approved
    sound = "桥下传来两声木船撞击石桩的响动。"
    agg = flow.setup_review(
        approved, sound + flow.DONE + "又过了半刻，" + sound, [flow.item(flow.DONE)]
    )
    draft = agg.candidate
    questions = tuple(q for q in overlap.scan(draft.version, agg.changes) if not q.retained)
    assert len(questions) == 1
    early, late = questions[0].citations
    assert early.quote == late.quote == sound[:-1] and early.spans != late.spans
    flow.send(approved, 1, "independent", questions=questions)
    flow.send(approved, 2, "compare", questions=questions)
    audit = flow.audit(approved, questions=questions).result()
    assert audit.passed and audit.aggregate == agg
    assert svc.db.read(lambda c: review.effective(c, store, snapshot, plan.task)) == agg

    worker = compare.run(overlap, approved, library, effective=review.effective)
    pending = worker.run()
    assert (
        pending.status == "verify"
        and pending.questions == questions
        and not worker.confirm(pending)
    )
    resolved = worker.resolve(pending, review.overlap_verdicts(store))
    assert resolved.passed and resolved.extract == agg.digest and resolved.review == audit.receipt
    assert resolved.candidate == draft and worker.confirm(resolved)
    assert svc.db.read(lambda c: worker.fence(c, resolved))
    receipts = svc.db.read(
        lambda c: c.execute(
            """SELECT operation,receipt_id,task_id FROM receipts
        WHERE book_id=? AND expected=? AND actual=? AND operation IN ('candidate_overlap','candidate_review')
        ORDER BY receipt_id""",
            (svc.book, snapshot.snapshot_id, snapshot.snapshot_id),
        ).fetchall()
    )
    assert [row["operation"] for row in receipts] == ["candidate_review", "candidate_overlap"]
    assert (
        receipts[0]["receipt_id"] == audit.receipt
        and receipts[1]["task_id"] == draft.comparison_task
    )
    svc.db.write(lambda c: ending.revoke(c, snapshot, plan.permit))
    assert not svc.db.read(lambda c: worker.fence(c, resolved))
    assert not worker.confirm(resolved)
    with pytest.raises(ValueError):
        svc.db.read(lambda c: review.effective(c, store, snapshot, plan.task))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
