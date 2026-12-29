"""MH. Use actual D09/D10/D12 candidates, C08 ports and adoption transactions."""

import json

import pytest

from novel.gateway.dispatch import DispatchError
from novel.planning import joint, resources
from novel.planning.bounds import Interval
from tests import test_planning_book as book
from tests import test_planning_chapter as chapter
from tests import test_planning_volume as volume
from tests.test_planning_chapter import comparison_for as comparison_for
from tests.test_planning_chapter import fixture as fixture
from tests.test_planning_chapter import opened as opened
from tests.test_planning_chapter import prepared as prepared
from tests.test_planning_chapter import ready as ready
from tests.test_planning_chapter import source as source

pytestmark = pytest.mark.offline


def arrival(stage, delay, *, source="渡口记录1", allowed=True):
    # A single fixed launch leaves at 1. Only the four-tick route reaches the meeting at 5.
    road = resources.Road("船", "东岸", "西岸", Interval(delay, delay), allowed=allowed)
    spec = resources.Resources(
        stage,
        source,
        (resources.Pool("船"),),
        (resources.Use(0, ("船",), "东岸", release=1), resources.Use(1, ("船",), "西岸")),
        (road,),
    )
    return joint.Terms(
        events=(joint.Event(1, day=Interval(5, 5), duration=Interval(1, 1)),), resources=spec
    )


def exercise(agent, stage):
    live = arrival(stage, 5)
    first = agent.gateway.committer.current()

    def read(role, graph, problem, selected):
        assert role == stage and problem.snapshot == first
        assert problem.digest == graph.digest and selected.trial.problem == problem
        return live

    agent.terms = read
    with pytest.raises(ValueError, match="joint_infeasible"):
        agent.adopt()
    live = arrival(stage, 4, allowed=None)
    with pytest.raises(ValueError, match="joint_pending"):
        agent.adopt()
    assert agent.gateway.committer.current() == first
    live = arrival(stage, 4)
    receipt = agent.adopt()
    assert receipt == agent.adopt()
    approval = json.loads(agent._adoption()["comparison"])["approval"]
    proof = approval["joint"]
    assert proof["terms"]["resources"]["stage"] == stage
    assert proof["witness"]["allocation"]["legs"][0]["arrival"] == 5


def test_case_D09_decidable_alternative_has_a_checked_route(ready, comparison_for):
    _, (cfg, svc, store, _), _, _ = ready
    data = book.plan()
    a = data["分卷草案"][0]["关键行动"][0]
    a["前提"] = [[dict(引用="记录1", 条件="未核来信")], [dict(引用="记录2", 条件="无")]]
    sent = book.send(ready, "P01", "main", data)
    assert sent.status() == "review" and sent.trial().problem.coupled
    agent = book.send(
        ready, "P02", "book", book.review(), comparison=comparison_for(store, svc.book, cfg.subject)
    )
    exercise(agent, "D09")
    proof = json.loads(agent._adoption()["comparison"])["approval"]["joint"]
    assert proof["witness"]["events"][0]["route"] == 2
    # Dropping the site reader between the book and volume stages cannot waive the crossing.
    from novel.planning import volume as module

    opened = module, ready, agent.comparison, agent.gateway.committer.current()
    local = volume.draft(opened)
    local["近期行动"][0]["有序行动"][0]["前提"] = [a["前提"][1]]
    volume.send(opened, "P03", local)
    child = volume.send(opened, "P02", volume.review(local))
    with pytest.raises(ValueError, match="joint_terms_required"):
        child.adopt()


def test_case_D10_joint_approval_and_drift_at_commit(opened):
    data = volume.draft(opened)
    data["近期行动"][0]["有序行动"][0]["前提"] = [
        [dict(引用="记录1", 条件="未核来信")],
        [dict(引用="记录2", 条件="无")],
    ]
    volume.send(opened, "P03", data)
    agent = volume.send(opened, "P02", volume.review(data))
    versions = iter(("原路", "改路"))
    agent.terms = lambda *_: arrival("D10", 4, source=next(versions))
    with pytest.raises(ValueError, match="joint_changed"):
        agent.adopt()
    # The failed commit retains its original short-lived lease.
    opened[1][1][3].seconds += 100
    exercise(agent, "D10")


@pytest.mark.parametrize("available", [False, True])
def test_case_D12_real_chapter_plan_must_not_outrun_the_boat(prepared, available):
    data = chapter.proposal(prepared)
    # Only M1 is in the scene. When the unproved letter gates M1, even
    # a feasible crossing cannot make the unlisted alternative usable.
    conditional, unconditional = ("M2", "M1") if available else ("M1", "M2")
    data["必要结果及依据"][0]["前提"] = [
        [dict(引用=conditional, 条件="未核来信")],
        [dict(引用=unconditional, 条件="无")],
    ]
    if not available:
        with pytest.raises(DispatchError) as err:
            chapter.send(prepared, "P07", data)
        assert err.value.diagnostic == "missing_scene_proof"
        return
    chapter.send(prepared, "P07", data)
    agent = chapter.send(prepared, "P02", chapter.report(data))
    exercise(agent, "D12")
