"""K04. No new commitments are inferred from a locked consequence."""

from dataclasses import replace

import pytest

from novel.memory import search
from tests import test_next_volume as roll
from tests.continuation_fixtures import line
from tests.test_continue_window import next_plan as next_plan
from tests.test_next_volume import approved as approved
from tests.test_next_volume import assigned as assigned
from tests.test_next_volume import base as base
from tests.test_next_volume import closed as closed
from tests.test_next_volume import comparison_for as comparison_for
from tests.test_next_volume import first_lock as first_lock
from tests.test_next_volume import fixture as fixture
from tests.test_next_volume import library as library
from tests.test_next_volume import opened as opened
from tests.test_next_volume import ordinary_first as ordinary_first
from tests.test_next_volume import planned as planned
from tests.test_next_volume import ready as ready
from tests.test_next_volume import released as released
from tests.test_next_volume import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def private(opened, receipt):
    from novel.planning import outcomes

    _, (_, (cfg, svc, store, _), _, _), _, _ = opened
    s = receipt.actual
    (root,) = receipt.successors
    directory = search.Search(
        svc.db,
        store,
        lambda c, r: search.View(s, r["task_id"], r["acceptance"], s.last_chapter, None),
    )
    report = outcomes.read(
        directory,
        root,
        search.Query("名册"),
        event=1 if s.last_chapter == 1 else 5,
        people=(1, 3),
        volume=1 if s.last_chapter == 4 else None,
    )
    return report, directory, root, cfg, svc


def test_case_K04_transition_has_no_scene_quota_or_emotion_task(next_plan, opened):
    from novel.workflow import graph

    result, scope, root, _, svc = private(opened, next_plan)
    assert result.cause.row.source.quote == line(1)
    assert result.history.snapshot == next_plan.actual
    assert result.specialties() == ()
    assert result.specialties(reactions=True) == ("S07",)
    assert result.specialties(elapsed=True) == ("S06",)
    assert not result.missing.intersection(result.informed)
    assert 3 in result.missing
    keys = list(result.impacts.actions)
    near, mid, fourth, late = (result.route(key) for key in sorted(keys, key=result.due))
    assert (near.destination, mid.destination, late.destination) == ("P07", "P03", "F02")
    assert (near.due, mid.due, fourth.due, late.due) == (2, 3, 4, 5)
    assert late.recheck == 4 and late.source == result.cause.row.source
    assert late.lock == result.history.chain.receipt and late.plan == result.history.snapshot.plan
    assert len(late.requirements) == 1 and late.requirements[0].status == "待写"
    assert late.status == "复核"
    assert result.route(near.action, heard=((1, "未收到的事"),)).status == "待查"
    with pytest.raises(ValueError, match="unknown_action"):
        result.route((999, 1))
    assert result.protected(2) == (3,)
    assert result.protected(5) == (3,)
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == next_plan.actual
    assert svc.db.read(lambda c: graph.current(c, svc.book, root)["state"]) == "ready"
    scope.close()


def test_case_K04_after_handoff_old_result_cannot_be_promised_again(opened, closed):
    receipt = roll.transition(closed)
    result, scope, root, _, svc = private(opened, receipt)
    assert result.cause.row.source.quote == roll.CIRCLE
    assert not result.promises and not result.history.outstanding
    (kept,) = result.history.by_result(6)
    assert kept.source.row.source.quote == roll.PROMISE
    assert result.protected(5) == (3,)
    assert result.skip(5) == "保留行动"
    assert result.impacts.links and result.results
    assert all(result.cause.event in result.impacts.links[i] for i in result.results)
    roll.proceed(opened, closed, receipt.receipt_id)
    with pytest.raises(ValueError):
        svc.db.read(lambda c: result.fence(c, scope, root))
    scope.close()


def test_case_K04_exclusive_use_cannot_overlap_a_time_skip(next_plan, opened):
    from novel.planning import joint
    from novel.planning import resources as r

    result, scope, _, _, _ = private(opened, next_plan)
    first = r.Use(0, ("独舟",), "码头", start=1, release=5)
    other = replace(first, start=4, release=8)

    def terms(use):
        return joint.Terms(
            resources=r.Resources("D10", "渡口排程", (r.Pool("独舟"),), (first, use))
        )

    assert result.skip(1, terms=terms(other)) == "退排程"
    assert result.skip(1, terms=terms(replace(other, start=5))) == "可省略"
    assert result.skip(2, terms=terms(replace(other, start=5))) == "保留行动"
    scope.close()


@pytest.mark.parametrize("perceived", [True, False])
def test_case_K04_only_the_actual_reader_can_change_course(request, opened, monkeypatch, perceived):
    from tests.continuation_fixtures import sample

    original = sample.flow.setup_review

    def perception(grant, text, rows):
        receivers = [*rows[0]["感知者"]]
        if perceived:
            receivers.append(dict(原称="许川", 所见所闻="查清1号船"))
        return original(grant, text, [dict(rows[0], 感知者=receivers)])

    monkeypatch.setattr(sample.flow, "setup_review", perception)
    advance = request.getfixturevalue("next_plan")
    if perceived:
        # This chapter mentions 许川 but E10 did not resolve his identity.
        # A new claim naming him must not promote unconfirmed evidence.
        with pytest.raises(ValueError, match="unconfirmed_result"):
            private(opened, advance)
        return
    result, scope, *_ = private(opened, advance)
    near = min(result.impacts.actions, key=result.due)
    for person, words in ((3, "查清1号船"), (1, "查清2号船")):
        named = result.route(near, heard=((person, words),))
        assert named.status == "待查" and not named.received
    confirmed = result.route(near, heard=((1, "查清1号船"),))
    assert confirmed.status == "可规划"
    assert confirmed.received[0][1].event == result.cause.event
    # Preserve a route not based on this news.
    assert result.route(near).status == "可规划"
    scope.close()


def test_case_K04_specialties_use_the_original_grant_and_shared_schedule(next_plan, opened):
    from novel.memory import inquiry, voice
    from novel.planning import joint, resources, timelines
    from novel.planning.design import Design
    from novel.planning.split import Brief, Splitter
    from tests.integration.learning.replay import Script
    from tests.test_design import choice, result
    from tests.test_memory_inquiry import WHO
    from tests.test_planning_split import apply, design

    impact, scope, parent, cfg, svc = private(opened, next_plan)
    script = Script(cfg, svc)
    client = script.gateway()
    engine = Splitter(client, inquiry.Inquiry(client, scope, WHO))
    lookup = timelines.topic(scope, parent, 1, impact.cause.row.source, "名册")
    brief = Brief(
        "交接", "要用哪条路线？", "决定会合处", "不可略去交接", ("渡口", "码头"), topic=lookup
    )
    terms = joint.Terms(resources=resources.Resources("D10", "查验"))
    jump = timelines.Materials(
        scope,
        parent,
        brief,
        voice.Scene(1, 3, 3, "渡口"),
        day=1,
        records=(
            timelines.Proposition(
                "名册", "观察", 0, "查清1号船", timelines.Mark(1, impact.cause.row.source)
            ),
        ),
        schedule=impact.schedule(terms),
    )
    ticket = "会合"
    assert impact.design(engine, ticket, brief) is None
    assert not script.calls
    work = [dict(design(1), 卡号="S07"), dict(design(2, scope="码头"), 卡号="S06")]
    script.expect("B03", "P07", apply())
    script.expect("P04", "main", dict(决定="拆分", 理由="分开核对", 条目=work))
    split = engine.run(parent, ticket, brief)
    with pytest.raises(ValueError, match="required_scene"):
        impact.design(engine, ticket, brief, reactions=True, elapsed=jump, through=2)
    job = impact.design(engine, ticket, brief, reactions=True, elapsed=jump, through=1)
    assert isinstance(job, Design)
    for entry, label in (("渡口", "后果与获知途径"), ("码头", "名册")):
        answer = choice(entry)
        answer["本书依据"] = [dict(材料编号="M1", 段号=1, 引句="查清1号船")]
        script.expect("P05", "main", answer, line(1), label)
    script.expect("P06", "main", result())
    for node in split.nodes:
        job.execute(node.task)
    job.execute(split.merge)
    chosen = job.result()
    assert len(chosen.used) == 2 and not script.queue
    assert svc.db.read(lambda c: job.fence(c, chosen))
    scope.close()
