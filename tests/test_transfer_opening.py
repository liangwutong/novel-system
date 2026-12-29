"""Historical replay must never turn an expected handoff into opening memory."""

import pytest

from novel.memory import transfer
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline


def test_case_E02_opening_without_a_plan_has_no_predicted_handoff(ready):
    _, (_, service, _, _), _, snapshot = ready
    basis = service.db.read(lambda c: transfer.initial(c, snapshot))
    view = transfer.View(basis)
    assert view.amount("实体2", "持有", "实体1") == 1
    assert not view.obligations and not view.credits
    assert basis.identify("许川") is None
