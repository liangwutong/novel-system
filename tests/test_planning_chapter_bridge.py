"""Check actual D11→D12 issuance under U05, including failure after permit insertion."""

import pytest

from novel.workflow import graph
from tests import test_planning_chapter as drafting
from tests import test_planning_ending as closing
from tests import test_planning_volume as volume
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


@pytest.fixture
def planned(end, opened):
    from novel.planning import chapter

    m, case, gw, head, _ = end
    prepared = (chapter, case, gw, opened[2], head, [], volume.draft(opened))
    p = chapter.ChapterPlan(gw, case[2], drafting.ROLES, comparison=opened[2])
    with pytest.raises(ValueError):
        p.schedule()
    closing.send(end, closing.propose())
    with pytest.raises(ValueError):
        p.schedule()
    closing.send(end, closing.review())
    data = drafting.proposal(prepared)
    drafting.send(prepared, "P07", data)
    worker = drafting.send(prepared, "P02", drafting.report(data))
    return worker, prepared


def test_case_D12_actual_closing_permit_is_atomic(planned, monkeypatch):
    from novel.planning import ending

    worker, (chapter, (_, svc, _, clock), _, _, head, _, _) = planned
    original = ending.issue

    def crash(*args):
        original(*args)
        raise RuntimeError("after_permit")

    with monkeypatch.context() as scope:
        scope.setattr(ending, "issue", crash)
        with pytest.raises(RuntimeError, match="after_permit"):
            worker.adopt()
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == head
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM terminal_permits").fetchone())
    from novel.workflow.lease import Lost

    with pytest.raises(Lost, match="already_owned"):
        worker.adopt()
    clock.seconds += 91
    result = worker.adopt()
    assert worker.adopt() == result
    approved = svc.db.read(lambda c: chapter.results(c, result.actual))
    permit = svc.db.read(lambda c: ending.active(c, result.actual, approved.permit))
    assert (permit.chapter, permit.version, permit.start_receipt) == (
        1,
        approved.version,
        approved.start_receipt,
    )
    assert permit.requirements == (3,) and permit.duties == closing.DUTIES
    assert not approved.pending and result.actual.memory == head.memory
