"""H08. An adopted H06 choice is revisited only after this chapter has its own answer."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.material import RecordRef, Request
from novel.core.rights import RightsError
from novel.gateway.approval import Approvals
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import ReplySchema
from novel.learning.compose import Offer
from novel.learning.question import Desk
from novel.planning import chapter
from novel.planning.proposals.run import Boundary, Fork
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.workflow import graph
from tests import test_alternatives_chain as prior
from tests import test_planning_chapter as chapters
from tests import test_planning_volume as volumes
from tests import test_proposals_flow as proposals
from tests.test_alternatives_chain import (
    APPROVE,
    GRANT,
    REVIEWER,
    Tape,
)
from tests.test_alternatives_chain import comparison_for as comparison_for
from tests.test_alternatives_chain import fixture as fixture
from tests.test_alternatives_chain import opened as opened
from tests.test_alternatives_chain import ready as ready
from tests.test_alternatives_chain import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


def prepared(opened, tmp_path, *, independent=True, related=True):
    data = volumes.draft(opened, 3, prep=True)
    first = data["近期行动"][0]["有序行动"][0]
    first["可改范围"]["类别"] = "关系"
    if not related:
        first["可改范围"].update(办法=False, 可变处="无")
    worker = volumes.send(opened, "P03", data)
    case = opened[1][1]
    tape = Tape()
    tape.frames = [(("L04", "main"), prior.q.SAMPLE), APPROVE]
    raw = prior.controller(worker, tape, case).request()
    revised = deepcopy(data)
    revised["近期行动"][0]["有序行动"][0]["行动"]["描述"] = "沈禾问过艄公，再查验渡船一号名册"
    if not related:
        revised["近期行动"][0]["有序行动"][0]["可改范围"].update(办法=True, 可变处="查证方式")
    original = volumes.review(data)
    original["结论"] = "定点改计划"
    original["核对项"][1]["判定"] = "缺口"
    original["处理范围"].update(受影响行动=[1], 最小改处="先请艄公出示名册")
    with prior.learn(tmp_path, raw, worker) as (reader, port, sample):
        flow = prior.controller(worker, tape, case, reader=reader, port=port)
        tape.frames = [
            (("P02", "volume"), original),
            APPROVE,
            (("P03", "alternate"), revised),
            (("P02", "volume"), volumes.review(revised)),
        ]
        flow.adopt(lambda _: sample)
        assert not tape.frames
        assert worker.db.read(
            lambda c: c.execute("SELECT adoption FROM learning_uses").fetchone()[0]
        )
    cfg, service, store, _ = case
    tape.cfg = cfg
    gateway = replay_gateway(
        cfg, service, Authority(lambda *_: GRANT), replay=tape, approval=Approvals(service)
    )
    plan = chapter.ChapterPlan(
        gateway,
        store,
        {
            **proposals.ROLES,
            "W01": REVIEWER,
            "A02": prior.Receiver("A02", "deepseek", "cn", 0, False, False),
        },
        comparison=opened[2],
    )
    desk = Desk(gateway, gateway, lambda _: prior.PERMIT, flow.desk.reader, REVIEWER)
    fork = Fork(plan, Boundary(("实体1",), ("目送渡船",)) if independent else None)
    initial = chapters.proposal((revised,))
    if independent:
        initial.update(
            可选行动=[],
            比较项=dict(
                场序=1,
                行动序列=[dict(来源="必要结果及依据", 序号=1)],
                后续影响=[],
                不确定事项=[],
            ),
        )
        assert fork.schedule() == ("P07", "A01")
        tape.frames = [(("P07", "compare"), initial), (("A01", "main"), {"决定": "按原意写"})]
        fork.execute("P07")
        fork.execute("A01")
    else:
        tape.frames = [(("P07", "main"), initial)]
        plan.execute(*plan.schedule())
    assert not tape.frames
    tape.calls.clear()
    return fork, desk, tape, initial


@contextmanager
def examples(tmp_path, raw, fork, tape):
    from novel.planning.design import Reading

    root = tmp_path / "chapter"
    root.mkdir()
    p = fork.plan
    with prior.learn(root, raw, p) as (reader, port, sample):
        (offer,) = sample.offers
        target = p.receivers["P07"]
        rules = tuple(
            replace(r, receiver=target) if r.receiver and r.receiver.role == "P07" else r
            for r in offer.grant.rules
        )
        grant = replace(offer.grant, name="章节专用", rules=rules)
        reader.authority.issue(grant)
        p.gateway = replay_gateway(
            tape.cfg,
            p.service,
            Authority(lambda *_: GRANT, reader),
            replay=tape,
            approval=Approvals(p.service),
        )
        p.comparison = port
        yield Reading((Offer(offer.ref, grant),), lambda _: sample.links, sample.sources)


def test_case_H08_no_prior_choice_does_not_query(opened):
    from novel.planning.compare.reading import Reading

    fork, script = proposals.build(opened)
    fork.run()
    desk = Desk(
        fork.plan.gateway,
        fork.plan.gateway,
        lambda _: pytest.fail(),
        prior.Receiver("L04", "deepseek", "cn", 0, False, False),
        REVIEWER,
    )
    assert Reading(fork, desk).request() is None
    assert len(script.calls) == 2


def test_case_H08_local_gap_stops_even_without_branch(opened, tmp_path):
    from novel.planning.compare.reading import Reading

    fork, desk, tape, _ = prepared(opened, tmp_path, independent=False)
    tape.frames = [(("L04", "main"), prior.q.LOCAL)]
    for _ in range(2):
        reading = Reading(fork, desk)
        with pytest.raises(ValueError, match="book_lookup_required"):
            reading.request()
        assert desk.pending_lookup(reading.topic) == prior.q.LOCAL
    assert not tape.frames and len(tape.calls) == 1


def test_case_H08_revisit_one_question_and_approved_example(opened, tmp_path):
    from novel.planning.compare.reading import Reading

    fork, desk, tape, _ = prepared(opened, tmp_path)
    tape.frames = [(("L04", "main"), prior.q.SAMPLE), APPROVE]
    raw = Reading(fork, desk).request()
    study = Reading(fork, desk)
    assert raw and study.request() == raw and "沈禾" not in raw.decode()
    assert [k for k, _ in tape.calls] == [("L04", "main"), ("W01", "main")]
    assert prior.q.SAMPLE["眼前写法"] in tape.calls[0][1] and "艄公" in tape.calls[0][1]
    assert "沈禾查验渡船1号的名册" not in tape.calls[0][1]  # rejected P03
    data, _, row = fork._inputs()
    ref = RecordRef(fork.b, "提案", row["original"], 1)
    req = Request(fork.b, "planning", 101, "merge101", data.snapshot, {}, parent=data.parent)
    other = RecordRef(fork.b, "获选变化", 100, 1)
    job = Job(
        req,
        ReplySchema(RoundKey("P07", "merge"), chapter.Proposal),
        (
            *chapter.blocks(data, dict(mode="merge"), (), req.task_id),
            Block("本案", "先向艄公核对账目", ref, "proposal"),
            Block("获准变化或阅读材料", "务必核对名册", other),
        ),
        fork.plan.receivers["P07"],
        "planning",
        study.topic.viewpoint,
        0,
        0,
        reviewer=REVIEWER,
        chapter=1,
    )
    with examples(tmp_path, raw, fork, tape) as sample:
        gw = fork.plan.gateway
        pkg, ledger, sources = study.package(lambda r: sample if r == raw else pytest.fail(), job)
        assert sources == sample.sources and "务必核对名册" in pkg.compiled.user
        assert prior.example.TEXT[0] in pkg.compiled.user and "L08" in pkg.compiled.template.parts
        assert study.package(lambda _: pytest.fail(), job)[0] == pkg
        with pytest.raises(ValueError):
            study.package(
                lambda _: pytest.fail(), replace(job, blocks=(Block("本案", "弃案", other),))
            )
        fork.plan._claim(data.parent)
        fork.db.write(
            lambda c: graph.add(
                c,
                fork.b,
                "planning",
                (
                    graph.Task(
                        100, "check", data.snapshot.snapshot_id, "核读", "W01", parent=data.parent
                    ),
                    graph.Task(
                        101, "plan", data.snapshot.snapshot_id, "合流", "P07", parent=data.parent
                    ),
                ),
                (graph.Edge(101, 100),),
            )
        )
        pin = ledger.stage(pkg)
        with pytest.raises(PermissionError, match="missing_approval"):
            ledger.ready(pkg)
        review = gw.approval.prepare(
            gw,
            replace(req, task_id=100, request_id="review100"),
            (pkg.job,),
            limits=Block("限制", "不许借用外书事实", other),
            basis=Block("私有依据", "核对名册", other, "private"),
        )
        tape.frames = [APPROVE]
        review.run(gw, fork.plan._claim)
        assert ledger.ready(pkg) == pin
        access = desk.access
        desk.access = lambda _: None
        with pytest.raises(ValueError, match="permission_changed"):
            ledger.ready(pkg)
        desk.access = access
        assert (
            ledger.compare(pin, sources[0].comparison).citations[0].quote == prior.example.TEXT[0]
        )
        gw.authority.reader.authority.revoke(sample.offers[0].grant)
        with pytest.raises(RightsError):
            ledger.ready(pkg)


def test_case_H08_same_actor_in_unrelated_parent_is_not_a_revisit(opened, tmp_path):
    from novel.planning.compare.reading import Reading

    fork, desk, tape, _ = prepared(opened, tmp_path, related=False)
    assert Reading(fork, desk).request() is None and not tape.calls
