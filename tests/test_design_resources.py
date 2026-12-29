"""H10. Specialized branches share the parent H04/05 clock, not model-estimated feasibility."""

import pytest

from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_resources import LAYOUT, schedule
from tests.test_planning_resources import plan as plan

pytestmark = pytest.mark.offline


def test_case_H10_route_requires_verified_resource_witness(plan):
    from novel.planning.design import Trial

    joint, resources, g = plan
    ok = Trial(g, LAYOUT, schedule(joint, resources, "D10", 14))
    late = Trial(g, LAYOUT, schedule(joint, resources, "D10", 13))
    assert ok.check() and not late.check()
