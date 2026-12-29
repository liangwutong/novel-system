"""J04. A superseded terminal permit cannot authorize the reissued assignment."""

import pytest

from novel.planning import chapter, ending
from tests import test_planning_chapter as drafting
from tests import test_planning_ending as closing
from tests.test_writing_dispatch import assigned as assigned
from tests.test_writing_dispatch import base as base
from tests.test_writing_dispatch import comparison_for as comparison_for
from tests.test_writing_dispatch import end as end
from tests.test_writing_dispatch import fixture as fixture
from tests.test_writing_dispatch import opened as opened
from tests.test_writing_dispatch import opened_decision as opened_decision
from tests.test_writing_dispatch import planned as planned
from tests.test_writing_dispatch import ready as ready
from tests.test_writing_dispatch import released as released
from tests.test_writing_dispatch import setup as setup
from tests.test_writing_dispatch import source as source
from tests.test_writing_dispatch import stage as stage

pytestmark = pytest.mark.offline


def test_case_J04_terminal_boundary_needs_new_closing_decision(
    setup, assigned, opened_decision, opened, end
):
    from novel.writing.resolution import Resolution, planning
    from tests.test_gateway_approval import claim

    _, prepare, d, batch, grant = setup
    _, case, s, plan = assigned
    db = case[1].db
    style = batch.items[-1]
    work, replay = prepare(
        dict(
            决定="提请规划",
            目标问题号=style.alias,
            设定=style.focus,
            影响=style.effect,
            能否绕开=False,
        )
    )
    work.submit(claim(d.gateway, d.job.request.task_id))
    replay.finish()
    assert Resolution(work, opened_decision[-1]).run().status == "P07"
    worker = chapter.ChapterPlan(d.gateway, case[2], drafting.ROLES, comparison=opened[2])
    root = planning.open_plan(work, worker)
    assert root != plan.position.task
    with pytest.raises(ValueError):
        db.read(lambda c: ending.active(c, s, plan.permit))
    with pytest.raises(ValueError):
        worker.schedule()
    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    grant[0] = None
    with pytest.raises(ValueError, match="writing_revoked"):
        planning.replan(work, worker)
