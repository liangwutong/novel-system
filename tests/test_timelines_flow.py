"""H13. The real P07 parent sees planning layers. P08 only reopens authorized passages."""

from dataclasses import replace

import pytest

from tests.test_continue_window import approved as approved
from tests.test_continue_window import assigned as assigned
from tests.test_continue_window import base as base
from tests.test_continue_window import comparison_for as comparison_for
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import fixture as fixture
from tests.test_continue_window import library as library
from tests.test_continue_window import next_plan as next_plan
from tests.test_continue_window import opened as opened
from tests.test_continue_window import ordinary_first as ordinary_first
from tests.test_continue_window import planned as planned
from tests.test_continue_window import ready as ready
from tests.test_continue_window import released as released
from tests.test_continue_window import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_H13_separate_observations_from_later_interpretation(next_plan, opened):
    from novel.memory import inquiry, search, voice
    from novel.planning import joint, resources, volume
    from novel.planning import timelines as t
    from novel.planning.design import Design, Trial
    from novel.planning.split import Brief, Splitter
    from novel.workflow import graph
    from tests.continuation_fixtures import line
    from tests.integration.learning.replay import Script
    from tests.test_design import choice, result
    from tests.test_memory_inquiry import WHO, batch, ok
    from tests.test_planning_split import apply, design

    _, (_, (cfg, service, store, _), _, _), _, _ = opened
    db = service.db
    snap = next_plan.actual
    (host,) = next_plan.successors
    scene = voice.Scene(1, 3, 3, "渡口")
    visible = search.Visible((1, 1), 1, 1)
    writers = [search.View(snap, 58001, "P08", 1, 1, 1, (visible,), address="沈禾")]

    def authorize(c, row):
        if row["acceptance"] == "P08":
            return writers[0]
        return search.View(snap, row["task_id"], row["acceptance"], 1, None)

    directory = search.Search(db, store, authorize)
    index = db.read(lambda c: voice.read(c, store, snap, day=1))
    pin = index.chain.projection.reader[0]
    script = Script(cfg, service)
    gw = script.gateway()
    engine = Splitter(gw, inquiry.Inquiry(gw, directory, WHO))
    with pytest.raises(ValueError):
        t.topic(directory, host, 1, pin, "伪造船票")
    query = t.topic(directory, host, 1, pin, "名册")
    assert query.known[0].citation == pin
    script.expect(
        "W02", "main", batch(dict(ok(1, 1, 1, "查验名册，查清1号船"), 已证内容="查验名册")), line(1)
    )
    assert engine.inquiry.run(host, "当时所见", (query,)).action == "reapprove"
    brief = Brief("船期", "核对名册", "决定是否会合", "有实证", ("渡口", "码头"), topic=query)
    first = t.Proposition("查验", "观察", 0, "查清1号船", t.Mark(1, pin))
    guess = t.Proposition("缘由", "推断", 0, "私拟航次", t.Mark(1, pin), ("查验",))
    v = db.read(lambda c: volume.results(c, snap))
    schedule = Trial(
        v.book.graph, v.book.layout, joint.Terms(resources=resources.Resources("D10", "船期"))
    )
    items = [dict(design(1), 卡号="S05"), dict(design(2, scope="码头"), 卡号="S06")]
    script.expect("B03", "P07", apply())
    script.expect("P04", "main", dict(决定="拆分", 理由="分开核对", 条目=items))
    plan = engine.run(host, "查证", brief)
    for slot, origin in (("渡口", "私拟航次"), ("码头", "查验")):
        reply = choice(slot)
        reply["本书依据"] = [dict(材料编号="M1", 段号=1, 引句="查清1号船")]
        script.expect("P05", "main", reply, line(1), origin)
    script.expect("P06", "main", result())
    packets = t.Materials(
        directory, host, brief, scene, day=1, records=(first, guess), schedule=schedule
    )

    def job(data):
        return Design(engine, host, "查证", brief, read=data.read, trial=data.trial)

    private = replace(packets, records=(replace(first, actor=3),))
    with pytest.raises(ValueError, match="unproved_observation"):
        db.read(lambda c: private.read(c, plan.nodes[0]))
    for n in plan.nodes:
        job(packets).execute(n.task)
    job(packets).execute(plan.merge)
    hand = job(packets).result()
    assert len(hand.used) == 2 and not script.queue
    worker = job(packets)
    assert db.read(lambda c: worker.fence(c, hand))
    changed = replace(packets, records=(first, replace(guess, text="私拟改期")))
    with pytest.raises(ValueError, match="expired_design"):
        job(changed).result()

    def add(c):
        graph.create(c, service.book, "公开线索", snap.snapshot_id)
        graph.add(
            c,
            service.book,
            "公开线索",
            (graph.Task(58001, "prepare", snap.snapshot_id, "渡口", "P08", chapter=2),),
        )

    db.write(add)
    scene = voice.Scene(1, 1, 1, "渡口", mode="旁白")
    both = t.visible(directory, 58001, scene, (pin,))
    assert both and all(b.text == pin.quote and b.audience == ("P08",) for b in both)
    assert all("私拟" not in b.text for b in both)
    writers[0] = replace(writers[0], allowed=())
    assert not t.visible(directory, 58001, scene, (pin,))
    directory.close()
