"""H14. Test prior personal promises and result-by-result qualification on actual D07 graphs."""

from dataclasses import replace

import pytest

from tests.test_commission_extract import source as source
from tests.test_commission_resolve import person
from tests.test_opening_memory import commission, item
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def test_case_H14_previous_promise_is_still_citable_from_later_action(request, monkeypatch):
    from novel.memory.opening import Opening
    from novel.planning import actions
    from novel.planning import consequences as api

    records = [
        item(1, 1, "沈禾在渡口承诺归还账册。", "沈禾", "承诺", "归还账册", day="第1日"),
        item(2, 1, "第2日沈禾归还账册。", "沈禾", "归还", "账册", day="第2日", kind="前史"),
        item(1, 2, "沈禾须亲自取得收条。", "沈禾", "取得", "收条", kind="未来硬要求"),
    ]
    people = [
        person(1, "沈禾"),
        person(2, "沈禾", category="事项"),
        person(3, "沈禾", category="事项"),
    ]
    service, store = commission(request, monkeypatch, records, people, "保持不同")
    snap = Opening(service, store).publish().actual
    receipt = step("取得收条", result=("查验", "取回收条")) | {"依据": ["要求1", "要求3"]}
    for result in receipt["预期结果"]:
        result["受众"] = ["实体1"]
    g = service.db.read(lambda c: actions.build(c, snap, 1, [receipt]))

    def query(c):
        promises = api.promises(c, store, g, ((1, (2,)),))
        assert promises[1].status == "已履行" and promises[1].actions == (1,)
        assert promises[1].evidence[0].quote == "第2日沈禾归还账册。"
        assert promises[1].record.quote == "沈禾在渡口承诺归还账册。"
        assert g.requirements == (3,)
        with pytest.raises(ValueError):
            api.promises(c, store, g, ((1, (3,)),))
        return promises

    assert service.db.read(query) == service.db.read(query)

    from novel.planning import joint as j
    from novel.planning import resources as r
    from novel.planning.design import Trial
    from tests.test_planning_resources import LAYOUT, exact

    pool = (r.Pool("实体1"),)
    use = r.Use(1, ("实体1",), "渡口")
    route = r.Resources("D10", "核准", pool, (use,))
    work = Trial(
        g, LAYOUT, j.Terms(events=(j.Event(1, day=exact(1), duration=exact(1)),), resources=route)
    )
    grants = {k: "有效" + str(k.item) for k in g.outcomes}

    def assess(result, actor, slot, clock):
        assert actor == "实体1" and slot.site == "渡口" and clock.day == exact(1)
        return grants.get(result)

    approved = api.shared(work, (1,), assess)
    assert approved.check()
    blocked = replace(
        work,
        terms=replace(
            work.terms,
            resources=replace(route, uses=(use, r.Use(0, ("实体1",), "渡口", start=1, release=3))),
        ),
    )
    assert not api.shared(blocked, (1,), assess).check()
    old = approved.seal()
    grants[next(iter(grants))] = "已重核"
    assert api.shared(work, (1,), assess).seal() != old
    grants.pop(next(k for k in grants if k.item == 2))
    assert api.shared(work, (1,), assess) is None


def test_case_H14_later_rumour_needs_a_path_and_a_correct_audience(archive, tmp_path):
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party, derive
    from novel.memory.search import Note
    from novel.planning import consequences as api
    from novel.planning.book import Adopted
    from novel.planning.bounds import Interval
    from tests.test_candidate_extract import statement
    from tests.test_planning_resources import LAYOUT
    from tests.test_transfer import action, page

    actions, service, receipt = archive
    g = service.db.read(lambda c: actions.build(c, receipt.actual, 1, [step()]))
    scene = action("船行在渡口贴出告示，明日停航。", "船行", "告示", "张贴", "已张贴", "明日停航")
    news = dict(
        statement("知情", "第2日，沈禾听船夫说明日停航，仍旧将信将疑。"),
        主体="沈禾",
        对象="渡船",
        前态="不知情",
        后态="听闻",
        感知者=[],
        附项=dict(命题="明日停航", 途径="船夫转述", 态度="存疑"),
    )
    chapter = page(tmp_path, transfer, [scene, news], branch=None)
    first = Event(7, 1, 2, 1, chapter.changes[0], (Party("主体", "船行", 2),))
    last = Event(
        8,
        1,
        2,
        2,
        chapter.changes[1],
        (Party("知情者", "沈禾", 1, "明日停航", "船夫转述", "存疑"),),
    )
    projection = derive(transfer.Basis("舟", {}, (), (), ()), [first, last], day=2)
    report = api.Report(
        Adopted(None, g, LAYOUT, g.digest, "1", 1), projection, {}, 5, Interval(), None, {}
    )
    no = report.trace(7, (1,))
    assert not no.people[1].knowledge and not no.downstream
    notes = (Note((1, 2), causes=((1, 1),)),)
    observed = report.trace(7, (1,), notes=notes)
    assert observed.people[1].knowledge[0].stance == "存疑" and observed.downstream == (1,)
    assert not observed.people[2].knowledge
    assert not report.trace(7, (1,), notes=(replace(notes[0], counter=True),)).people[1].knowledge
