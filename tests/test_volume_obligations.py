"""D10. A volume may choose the method, never redefine an inherited outcome."""

import pytest

from novel.gateway.dispatch import DispatchError
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_volume import draft, send
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


def test_case_D10_rumour_does_not_fulfil_receipt_of_original(opened):
    data = draft(opened)
    outcome = data["近期行动"][0]["有序行动"][0]["预期结果"][0]
    assert outcome["完成标准"] == "许川收到原账册"
    outcome["完成标准"] = "许川听说有原账册"
    with pytest.raises(DispatchError, match="schema_error"):
        send(opened, "P03", data)
    assert opened[1][2].committer.current() == opened[3]
