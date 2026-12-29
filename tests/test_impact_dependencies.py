"""A condition is only discharged in its own group, at a particular adopted revision."""

from dataclasses import replace

import pytest

from novel.planning.actions import ResultRef
from tests.test_continue_chain import approved as approved
from tests.test_continue_chain import assigned as assigned
from tests.test_continue_chain import base as base
from tests.test_continue_chain import comparison_for as comparison_for
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import fixture as fixture
from tests.test_continue_chain import library as library
from tests.test_continue_chain import opened as opened
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import planned as planned
from tests.test_continue_chain import ready as ready
from tests.test_continue_chain import released as released
from tests.test_continue_chain import source as source
from tests.test_continue_dependencies import linked as linked
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def test_case_N09_alternatives_are_examined_separately(archive):
    from novel.planning.impact import Index, decide
    from novel.planning.impact.match import Match

    api, svc, receipt = archive
    first = step("查账", deadline="先于:交账")
    second = step("交账", routes=[["结果:查账:1", "记录1"], ["结果:查账:2"]])
    second["前提"][0][0]["条件"] = "须在场"
    s = receipt.actual
    g = svc.db.read(lambda c: api.build(c, s, 19, [first, second]))
    index = Index((g,))
    p, q, r = (19, 2, 1, 1), (19, 2, 1, 2), (19, 2, 2, 1)
    ref = ResultRef(s.book_id, 19, 1, 1)
    assert index.users[ref] == (p,)
    assert index.deadlines[3] == ((19, 1), (19, 2))
    assert index.before[19, 2] == ((19, 1),)
    assert index.dependencies[p].condition == "须在场"
    yes = Match("满足", (11,), ())
    no = Match("失效", (22,), ("改派",))
    wait = Match("待证", (), ())
    assert decide(g, 2, {p: yes, q: no, r: wait}).status == "待证"
    assert decide(g, 2, {p: yes, q: no, r: no}).status == "失效"
    ok = decide(g, 2, {p: yes, q: no, r: yes})
    assert (ok.status, ok.route) == ("满足", 2)
    assert decide(g, 2, {p: yes, q: yes, r: no}).route == 1
    assert decide(g, 2, {p: wait, q: yes, r: no}).route is None


@pytest.mark.parametrize(("opened", "linked"), [("later", "received")], indirect=True)
@pytest.mark.usefixtures("linked", "released")
def test_case_N09_real_lock_consumes_only_its_own_proved_result(first_lock, opened):
    from novel.planning import impact, volume
    from novel.planning.chapter import continuation

    _, (_, (_, svc, store, _), _, _), _, _ = opened
    s = first_lock.actual
    receipt = first_lock.receipt_id

    def check(c):
        slide = volume.roll(c, s, receipt)
        cue = continuation.read(c, store, s, receipt, actions=slide.keep[0].有序行动)
        graph = slide.previous.graph
        n = graph.version
        report = impact.read(c, store, s, receipt, cue=cue)
        assert report.links[cue.witness]
        assert report.actions[n, 2].status == "满足"
        from novel.memory import continuity

        chain = continuity.read(c, store, s, receipt=receipt)
        event = next(x for x in chain.projection.events if x.event == cue.event_id)
        disputed = replace(chain, projection=replace(chain.projection, unresolved=[event]))
        reviewed = impact.read(c, store, s, receipt, cue=cue, chain=disputed)
        assert reviewed.actions[n, 2].status == "待证"
        assert not continuation.read(c, store, s, receipt, chain=disputed).users
        for result in ("未能查清1号船", "查清1号船已离港", "查清2号船"):
            amended = event.row.item.model_copy(
                update={"附项": event.row.item.附项.model_copy(update={"结果": result})}
            )
            changed = replace(event, row=replace(event.row, item=amended))
            other = replace(chain, projection=replace(chain.projection, events=[changed]))
            assert (
                impact.read(c, store, s, receipt, chain=other, cue=cue).actions[n, 2].status
                != "满足"
            )
            assert not continuation.read(c, store, s, receipt, chain=other).users
        assert report.terms[n, 2, 1, 1].evidence == report.links[cue.witness]
        assert report.actions[n, 3].status == "等待"
        assert (n, 1) not in report.actions
        assert (n, 2) in report.touched
        assert not report.failed and not report.stopped
        assert report.lock == receipt and report.snapshot == s
        with pytest.raises(ValueError):
            impact.read(c, store, s, receipt + "0")
        with pytest.raises(ValueError):
            impact.read(c, store, replace(s, memory=s.memory + 1), receipt)

    svc.db.read(check)


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_N09_dispatch_does_not_trust_an_incomplete_result_archive(first_lock, opened):
    from novel.workflow import graph
    from novel.workflow.continue_book import advance

    _, (_, (_, svc, store, _), gateway, _), _, _ = opened
    count = svc.db.write(
        lambda c: c.execute("DELETE FROM chapter_result_events WHERE chapter=1").rowcount
    )
    assert count > 0
    response = advance(gateway, store, first_lock.receipt_id)
    assert not response.successors
    task = svc.db.read(lambda c: graph.current(c, svc.book, first_lock.successors[0]))
    assert task["reason"] == "changed_result_links" and task["state"] == "blocked"


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_N09_named_local_observation_is_retrievable_without_a_public_seam(first_lock, opened):
    from novel.memory import continuity

    _, (_, (_, svc, store, _), _, _), _, _ = opened
    story = svc.db.read(
        lambda c: continuity.read(c, store, first_lock.actual, receipt=first_lock.receipt_id)
    )
    (e,) = story.projection.events
    assert {(p.role, p.entity) for p in e.parties if p.entity} == {
        ("主体", 1),
        ("对象", 2),
        ("感知者", 1),
    }
    assert story.projection.known(1)[-1].event == e.event
    assert not story.projection.known(2)
