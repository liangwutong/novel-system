"""Both H06 candidate inspection and approval must use the book's live route evidence."""

import pytest

from tests import test_alternatives_chain as prior
from tests.test_alternatives_chain import comparison_for as comparison_for
from tests.test_alternatives_chain import fixture as fixture
from tests.test_alternatives_chain import opened as opened
from tests.test_alternatives_chain import ready as ready
from tests.test_alternatives_chain import source as source
from tests.test_joint_bridge_plans import arrival


@pytest.mark.offline
def test_case_H06_exclude_late_route_before_selecting_a_plan(opened):
    data = prior.volume.draft(opened)
    plan = prior.volume.send(opened, "P03", data)
    tape = prior.Tape()
    tape.frames = [(("L04", "main"), prior.q.GO), (("P02", "volume"), prior.volume.review(data))]
    flow = prior.controller(plan, tape, opened[1][1])
    condition = arrival("D10", 5)
    flow.plan.terms = lambda *_: condition
    with pytest.raises(ValueError, match="replan_required"):
        flow.adopt(lambda _: pytest.fail())
    assert not tape.frames and not flow.plan._adoption()
    condition = arrival("D10", 4)
    receipt = flow.adopt(lambda _: pytest.fail())
    assert receipt.actual.plan == opened[3].plan + 1 and not tape.frames
