"""MH. A P03 parent gets the used P06 decision, never both proposals or private notes."""

from dataclasses import replace

import pytest

from novel.memory import inquiry, search
from novel.planning import design, split, volume
from novel.workflow import graph
from tests import test_planning_volume as v
from tests.integration.learning.replay import Script
from tests.test_design import choice, result
from tests.test_memory_inquiry import WHO
from tests.test_planning_split import design as item
from tests.test_planning_split import issue
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = pytest.mark.offline


def prepare(opened):
    _, (_, (cfg, svc, store, _), _, _), comparison, snap = opened
    tape = Script(cfg, svc)
    gw = tape.gateway()
    evidence = volume.VolumePlan(gw, store, v.ROLES)._inputs()
    root = evidence.parent
    quote = evidence.opening.proof[1][0]
    searcher = search.Search(
        svc.db,
        store,
        lambda c, row: search.View(snap, row["task_id"], row["acceptance"], 0, None),
    )
    splitter = split.Splitter(gw, inquiry.Inquiry(gw, searcher, WHO))
    brief = split.Brief(
        "渡口交接",
        "双方怎样避免错过交接",
        "约定地点",
        "不改交付主体和原件",
        ("渡口", "码头"),
        evidence=(quote,),
    )
    for card, reply in issue(item(1), item(2, scope="码头")):
        tape.expect(card, "P03" if card == "B03" else "main", reply, quote.quote)
    admitted = splitter.run(root, "会面", brief)
    versions = {0: "合并", 1: "渡口原条件", 2: "码头原条件"}

    def restore():
        return design.Design(
            splitter, root, "会面", brief, read=lambda c, n: design.State(versions[n.number])
        )

    def plan(*bindings):
        return volume.VolumePlan(
            tape.gateway(),
            store,
            v.ROLES,
            comparison=comparison,
            designs=bindings,
        )

    work = restore()
    assert set(work.schedule()) == {n.task for n in admitted.nodes}
    for n, place in zip(admitted.nodes, ("渡口", "码头"), strict=True):
        decision = choice(place)
        decision["本书依据"][0].update(段号=quote.spans[0].paragraph, 引句=quote.quote)
        decision["拟议决定"]["行动"] = "渡口赴约" if n.number == 1 else "未采用的码头来信"
        tape.expect("P05", "main", decision, quote.quote)
        work.execute(n.task)
    assert work.schedule() == (admitted.merge,)
    tape.expect("P06", "main", result((1,)), "未采用的码头来信")
    work.execute(admitted.merge)
    hand = work.result()
    assert hand.used == (admitted.nodes[0].task,) and not tape.queue
    return plan, restore, hand, versions, tape


def test_case_MH_specialty_binding_survives_restart_and_ignores_unselected_changes(
    released, opened
):
    plan, restore, hand, versions, tape = prepare(opened)
    with pytest.raises(ValueError, match="missing_design"):
        plan().schedule()
    with pytest.raises(ValueError, match="expired_design"):
        plan((restore(), replace(hand, action="借用冒名决定"))).schedule()
    writer = plan((restore(), hand))
    assert writer.schedule() == (1,)
    with pytest.raises(ValueError, match="missing_design"):
        plan().job(1)
    text = v.draft(opened)
    text["本卷问题与各方选择"]["各方"][0]["选择"] = "许川与沈禾两人在渡口碰面"
    tape.expect("P03", "main", text, hand.action, hand.premises[0])
    versions[2] = "未采用项变化"
    recovered = restore()
    with pytest.raises(ValueError, match="parent_waiting"):
        recovered.result()
    resumed = plan((recovered, recovered.result(waiting=True)))
    assert resumed.schedule() == (1,)
    assert resumed.execute(1) == writer.execute(1)
    prompt = tape.calls[-1][1]
    assert all(word not in prompt for word in (hand.private, "未采用的码头来信", "暂停过户"))
    assert resumed.schedule() == (2,)
    tape.expect("P02", "volume", v.review(text), "许川与沈禾两人在渡口碰面")
    resumed.execute(2)
    assert hand.private not in tape.calls[-1][1] and not tape.queue
    selected = plan((restore(), hand)).adopt()
    assert selected == plan().adopt() and selected.actual.memory == opened[3].memory
    svc = tape.service
    chosen = svc.db.read(lambda c: volume.results(c, selected.actual))
    assert chosen.proposal.model_dump() == text
    assert chosen.task == selected.successors[0]
    assert svc.db.read(lambda c: graph.current(c, svc.book, chosen.task)["acceptance"]) == "F03"


def test_case_MH_specialty_rechecks_in_flight_and_during_adoption(released, opened, monkeypatch):
    plan, restore, hand, versions, tape = prepare(opened)
    worker = plan((restore(), hand))
    assert worker.schedule() == (1,)
    versions[1] = "依据已变"
    with pytest.raises(ValueError, match="expired_design"):
        worker.execute(1)
    versions[1] = "渡口原条件"
    data = v.draft(opened)
    tape.expect("P03", "main", data)
    worker.execute(1)
    assert worker.schedule() == (2,)
    tape.expect("P02", "volume", v.review(data))
    worker.execute(2)
    confirm = worker.comparison.confirm

    def revoke(*args):
        assert confirm(*args)
        versions[1] = "采用前已撤销"
        return True

    monkeypatch.setattr(worker.comparison, "confirm", revoke)
    with pytest.raises(ValueError, match="expired_design"):
        worker.adopt()
    assert worker.gateway.committer.current() == opened[3]
    assert not worker.db.read(lambda c: c.execute("SELECT 1 FROM volume_adoptions").fetchone())


def test_case_MH_selected_example_requires_the_same_comparison_window(tmp_path, request):
    """Re-read one actual G13 source. No fresh example is passed to P03."""
    from contextlib import contextmanager

    from novel.core.rights import Action, Selection, Use
    from tests import test_design_learn as learning
    from tests import test_memory_inquiry as memory
    from tests import test_planning_split as splits

    cfg = learning.cfg.__wrapped__(tmp_path)
    with contextmanager(memory.source.__wrapped__)(tmp_path, cfg, request) as src:
        case = splits.case.__wrapped__(cfg, src)
        s, tape, brief, audit, learn, _ = learning.enabled.__wrapped__(case, tmp_path, cfg)
        tape.frames = splits.direct(dict(item(1), 影响类型="关系转折")) + [
            ("P05", choice()),
            ("P05", choice()),
        ]
        ok = ("W01", {"条目": [learning.review.ALLOW]})
        audit.frames = [("L04", learning.question.SAMPLE), ok, ok]
        admitted = s.run(11, "学习", brief)
        work = design.Design(s, 11, "学习", brief, read=learning.state, learning=learn)
        work.execute(admitted.nodes[0].task)
        (packet,) = work.result().readings
        from novel.planning.volume.materials import check_readings

        def check(*receipts):
            s.db.read(lambda c: check_readings(c, memory.BOOK, (packet,), receipts))

        with pytest.raises(ValueError, match="missing_design_reading"):
            check()
        reader = s.gateway.authority.reader
        entry = s.db.read(
            lambda c: c.execute("SELECT released FROM learning_questions").fetchone()[0]
        )
        grant = learn.study(entry).sources[0].comparison
        use = Use(reader.subject, reader.project, grant.purpose, Action.COMPARE)
        reading = reader.prepare(use, (Selection(grant, learning.rights.MID),))
        check(reading)
        narrower = replace(learning.rights.MID, end=1)
        with pytest.raises(ValueError, match="missing_design_reading"):
            check(reader.prepare(use, (Selection(grant, narrower),)))
