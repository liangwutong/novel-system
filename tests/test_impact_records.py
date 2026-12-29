"""N09. Bind a final occurrence to the actual chapter, volume and whole-book graph numbers."""

import pytest

from novel.commit.publish import Publisher
from novel.memory import continuity
from novel.planning.actions import ResultRef
from tests import test_planning_chapter as drafting
from tests import test_review_protocol as review
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import next_plan as next_plan
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import preflight
from tests.test_continue_chain import second_checked as second_checked
from tests.test_continue_chain import second_draft as second_draft
from tests.test_preflight_ordinary import planned as window_plan  # noqa: F401
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as closing_plan  # noqa: F401
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case
from tests.test_publish_ordinary import ordinary_case as ordinary_case

pytestmark = pytest.mark.offline


@pytest.fixture
def planned(request, monkeypatch, opened):
    if not getattr(request, "param", False):
        return request.getfixturevalue("closing_plan")
    if request.param == "ordinary":
        return request.getfixturevalue("window_plan")
    proposal, answer = drafting.proposal, review.comparison

    def include_future(state):
        p = proposal(state)
        p["必要结果及依据"][0]["前提"] = [[dict(引用="M1", 条件="无")]]
        p["后续保留事项"] = [
            dict(待写项="向船家追问", 失效前提="无", 影响="确认昨日是否有客人登船")
        ]
        return p

    def loss(packet):
        data = answer(packet)
        for issue, row in zip(packet.issues, data["逐项裁定"], strict=True):
            if issue.kind == "前提":
                row.update(失效前提=list(issue.premises))
            if issue.kind == "变化":
                row.update(阅读疑点="指代")
        return data

    monkeypatch.setattr(drafting, "proposal", include_future)
    monkeypatch.setattr(review, "comparison", loss)
    return request.getfixturevalue("window_plan")


def published(pair):
    gate, req = pair
    plan = gate.confirm(req).plan
    issued = Publisher(gate).submit(req)
    chain = gate.db.read(
        lambda c: continuity.read(c, gate.store, issued.actual, receipt=issued.receipt_id)
    )

    def report():
        from novel.planning.impact.records import read

        return gate.db.read(lambda c: read(c, gate.store, chain))

    return gate, plan, chain, report


def test_case_N09_duty_maps_only_through_three_adopted_versions(terminal_case):
    gate, plan, chain, read = published(terminal_case)
    events = tuple(x.event for d in chain.duties if d.status == "fulfilled" for x in d.evidence)
    assert events
    v = plan.position.volume
    assert read().links == {
        ResultRef(gate.book, g.version, 1, 1): events for g in (plan.graph, v.graph, v.book.graph)
    }
    gate.db.write(
        lambda c: (
            c.execute(
                "DELETE FROM chapter_result_events WHERE version=?", (v.graph.version,)
            ).rowcount
        )
    )
    with pytest.raises(ValueError, match="changed_result_links"):
        read()


@pytest.mark.parametrize(("opened", "planned"), [("later", "invalid")], indirect=True)
def test_case_N09_local_result_and_numbered_vs_free_form_invalidation(ordinary_case):
    gate, plan, chain, read = published(ordinary_case)
    answer = read()
    assert not chain.last.request.payload["proof"]["actual"]
    assert answer.links == {
        ResultRef(gate.book, g.version, 1, 1): (chain.last.rows[0][0],)
        for g in (plan.graph, plan.position.volume.graph)
    }
    assert answer.invalid == ((plan.graph.version, 1, 1, 1),)
    (item,) = answer.pending
    assert (item.chapter, item.version, item.premise) == (1, plan.graph.version, 2)
    assert "向船家追问" in item.text and item.issue > 0
    gate.db.write(
        lambda c: (
            c.execute("DELETE FROM chapter_review_items WHERE item_no=?", (item.issue,)).rowcount
        )
    )
    with pytest.raises(ValueError, match="changed_impact_review"):
        read()


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize(("opened", "planned"), [("later", "ordinary")], indirect=True)
def test_case_N09_rolling_does_not_renumber_preceding_occurrences(
    ordinary_first, second_draft, second_checked
):
    from novel.planning import chapter

    gate, plan, chain, read = published(preflight(second_draft, second_checked))
    old = gate.db.read(lambda c: chapter.results(c, chain.frames[0].request.expected))
    assert plan.position.volume.graph.version != old.position.volume.graph.version
    expected = {}
    for f, a in zip(chain.frames, (old, plan), strict=True):
        assert f.rows[0][2].item.附项.结果 == f"查清{f.chapter}号船"
        for g in (a.graph, a.position.volume.graph):
            expected[ResultRef(gate.book, g.version, 1, 1)] = (f.rows[0][0],)
    assert len(expected) == 4 and read().links == expected
