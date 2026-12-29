"""E10. Never schedule writing directly after a non-terminal lock."""

import pytest

from novel.commit.publish import Publisher
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E10_impact_is_the_only_immediate_successor(ordinary_case):
    from novel.memory.replay import Replay

    run, req = ordinary_case
    receipt = Publisher(run).submit(req)
    for _ in range(2):
        restored = Replay(run.service, run.store).resume()
        assert not restored.frames[0].terminal and restored.stage == "impact"
        assert receipt.successors == (restored.task,)
    assert (
        run.db.read(
            lambda c: c.execute("SELECT count(*) FROM tasks WHERE acceptance='impact'").fetchone()[
                0
            ]
        )
        == 1
    )
