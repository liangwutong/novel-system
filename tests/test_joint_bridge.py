"""MH. Check the exact E08 ordinary chapter and verified locked prefix."""

from dataclasses import replace

import pytest

from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import next_plan as next_plan
from tests.test_continue_chain import preflight
from tests.test_continue_chain import second_checked as second_checked
from tests.test_continue_chain import second_draft as second_draft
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


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_E08_expired_crossing_and_commit_recheck(
    second_draft, second_checked, first_lock, monkeypatch
):
    from novel.commit.preflight import Preflight
    from novel.commit.publish import Publisher
    from novel.planning import joint

    old, raw = preflight(second_draft, second_checked)
    live = arrival("E08", 5)

    def read(stage, graph, p, state):
        assert stage == "E08" and graph.digest == p.digest
        assert state.candidate.version.text.sha256 == p.candidate_sha256
        assert len(p.locked) == 1 and p.last_receipt == first_lock.receipt_id
        assert p.actual == () and p.absent == (1,)
        return live

    gate = Preflight(old.release, old.comparison, old.report, old.title, terms=read)
    assert gate.prepare("超期").status == "无解"
    live = arrival("E08", 4, allowed=None)
    assert gate.prepare("路权待证").status == "待算"
    live = arrival("E08", 4)
    request = gate.prepare("可过").request
    assert request.payload["proof"]["actual"] == ()
    assert request.payload["proof"]["words"][:2] == raw.payload["proof"]["words"][:2]
    assert gate.restore("可过") == request
    assert not gate.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM chapter_preflights WHERE request_id IN ('超期','路权待证')"
        ).fetchone()
    )
    monkeypatch.setattr(joint, "_attempt", lambda *_a, **_k: pytest.fail("solver in final fence"))
    with pytest.raises(ValueError):
        old.confirm(request)
    live = replace(live, resources=replace(live.resources, source="版本2"))
    with pytest.raises(ValueError, match="joint_changed"):
        gate.confirm(request)
    live = arrival("E08", 4)
    assert Publisher(gate).submit(request).actual.last_chapter == 2


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_E14_continue_with_bound_resource_reader(first_lock, opened, library):
    from novel.workflow.continue_book.run import Continuation
    from tests.test_continue_runner import story

    plain, tape = story(opened, first_lock, library)
    seen = set()

    def read(stage, graph, problem, local):
        seen.add((stage, problem.snapshot.last_chapter))
        assert problem.last_receipt == first_lock.receipt_id
        assert len(problem.locked) == 1 and problem.digest == graph.digest
        return arrival(stage, 4)

    run = Continuation(
        plain.gateway,
        plain.store,
        plain.receivers,
        plain.comparison,
        policy=plain.policy,
        against=plain.against,
        terms=read,
    )
    state = run.run(through=2)
    assert seen == {("D10", 1), ("D12", 1), ("E08", 1)}
    assert state.snapshot.last_chapter == 2 and tape.queue[0][0] == ("P07", "main")
    assert (
        state.frames[-1].request.payload["proof"]["joint"]["terms"]["resources"]["stage"] == "E08"
    )
