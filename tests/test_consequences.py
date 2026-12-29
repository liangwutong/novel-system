"""H14. Take the P07 parent after the real first lock and carry the two cards through H10."""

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


def test_case_H14_two_specialties_keep_history_and_only_return_proposals(next_plan, opened):
    from novel.memory import inquiry, search
    from novel.planning import consequences as api
    from novel.planning.design import Design
    from novel.planning.split import Brief, Splitter
    from novel.workflow import graph
    from tests.continuation_fixtures import line
    from tests.integration.learning.replay import Script
    from tests.test_design import choice
    from tests.test_memory_inquiry import WHO
    from tests.test_planning_book import QUOTE
    from tests.test_planning_split import apply, design

    _, (_, (cfg, service, store, _), _, _), _, _ = opened
    db = service.db
    snap = next_plan.actual
    (parent,) = next_plan.successors
    history = db.read(lambda c: api.read(c, store, snap))
    assert (
        history.left == 4
        and history.words.high == history.words.low
        and history.words.low > 0
        and history.target > 0
    )
    duty = history.responsibilities[3]
    assert duty.status == "待写" and duty.record.quote == QUOTE and duty.high == 5
    assert not history.proof(duty.result)
    assert history.ending((duty.record,)).status == "write"
    assert history.ending(()).status == "read"

    def authorize(c, row):
        return search.View(snap, row["task_id"], row["acceptance"], 1, None)

    catalog = search.Search(db, store, authorize)
    script = Script(cfg, service)
    gw = script.gateway()
    engine = Splitter(gw, inquiry.Inquiry(gw, catalog, WHO))
    lookup = api.topic(catalog, parent, 1, search.Query("名册"))
    assert [h.citation.quote for h in lookup.known] == [line(1)]
    brief = Brief(
        "查验",
        "查验完还要做什么",
        "选择如何交付",
        "保留亲交",
        ("渡口", "码头"),
        topic=lookup,
        evidence=(duty.record,),
    )
    witness = history.projection.events[0]
    assert witness.row.source.quote == line(1)
    from tests.test_memory_inquiry import batch, ok

    script.expect(
        "W02", "main", batch(dict(ok(1, 1, 1, "查清1号船"), 已证内容="仅查验名册")), line(1)
    )
    answer = engine.inquiry.run(parent, "单查旧经历", (lookup,))
    assert answer.action == "reapprove" and answer.answers[0].excerpts == ("查清1号船",)

    for code, slot, expected in (
        ("S07", "后果与获知途径", "已查清"),
        ("S08", "结局约束与余量", "待写"),
    ):
        if code == "S08":
            brief = replace(
                brief, objective="终局查验", question="终章还要完成什么", decision="安排亲交的前提"
            )
        reader = api.Materials(catalog, parent, brief, event=witness.event, people=(1,))
        item = dict(design(1), 卡号=code, 输入=["M1", "M2"])
        ticket = "首场" + code
        script.expect("B03", "P07", dict(apply(), 前提=["M1", "M2"]))
        script.expect("P04", "main", dict(决定="直接设计", 理由="上案只需一个决定", 设计项=item))
        plan = engine.run(parent, ticket, brief)
        task = plan.nodes[0].task
        answer = choice()
        answer["本书依据"] = [dict(材料编号="M1", 段号=1, 引句="查清1号船")]
        script.expect("P05", "main", answer, slot, expected, line(1), QUOTE)
        job = Design(engine, parent, ticket, brief, read=reader)
        wrong = replace(reader, brief=replace(brief, evidence=()))
        with pytest.raises(ValueError, match="wrong_materials"):
            db.read(lambda c, wrong=wrong, node=plan.nodes[0]: wrong(c, node))
        job.execute(task)
        proposal = job.result()
        assert proposal.action == "请见证人在场"
        assert db.read(lambda c, job=job, proposal=proposal: job.fence(c, proposal))
        assert proposal == Design(engine, parent, ticket, brief, read=reader).result()
        assert db.read(lambda c: graph.current(c, service.book, parent)["state"]) == "ready"
        assert not db.read(lambda c: c.execute("SELECT 1 FROM terminal_permits").fetchone())
        assert db.read(lambda c: graph.head(c, service.book)) == snap
    assert not script.queue and len(script.calls) == 7
    catalog.close()
