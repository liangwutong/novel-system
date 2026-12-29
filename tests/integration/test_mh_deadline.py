"""MH. The same boat and same deadline apply from P01 to the chapter commit."""

import pytest

from novel.commit.preflight import Preflight
from novel.commit.publish import Publisher
from novel.planning.approval import PlanningSession
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_joint_bridge_plans import arrival
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline


@pytest.fixture(autouse=True)
def crossing(monkeypatch):
    # The shared upstream fixtures predate the optional book-level evidence reader.
    environment = {"delay": 4}
    stages = []

    def travel(stage, graph, problem, local):
        assert problem.digest == graph.digest and problem.snapshot.last_chapter == 0
        stages.append(stage)
        return arrival(stage, environment["delay"])

    def bind(cls):
        create = cls.__init__

        def start(self, *args, **kwargs):
            kwargs["terms"] = travel
            create(self, *args, **kwargs)

        monkeypatch.setattr(cls, "__init__", start)

    bind(PlanningSession)
    bind(Preflight)
    return environment, stages


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_MH_missed_deadline_preserves_the_candidate_without_lock(crossing, ordinary_first):
    gate, on_time = ordinary_first
    env, stages = crossing
    assert list(dict.fromkeys(stages)) == ["D09", "D10", "D12", "E08"]
    assert on_time.payload["proof"]["joint"]["witness"]["allocation"]["legs"][0]["arrival"] == 5
    env["delay"] = 5
    assert gate.prepare("误船").status == "无解"
    with pytest.raises(ValueError, match="joint_changed"):
        Publisher(gate).submit(on_time)
    assert not gate.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert (
        gate.db.read(lambda c: c.execute("SELECT count(*) FROM candidate_handoffs").fetchone()[0])
        == 1
    )
    env["delay"] = 4
    assert Publisher(gate).submit(on_time).actual.last_chapter == 1
