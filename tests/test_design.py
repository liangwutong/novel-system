"""H10. Use H09 admission, a local fixed T05 transport, H02 proofs and the real graph."""

import pytest

from tests.test_memory_inquiry import ORIGINAL, batch, ok
from tests.test_planning_split import case as case
from tests.test_planning_split import cfg as cfg
from tests.test_planning_split import design, direct, issue, record
from tests.test_planning_split import source as source

pytestmark = pytest.mark.offline


def choice(scope="渡口", *, used=(), gap=False):
    return dict(
        本书依据=[dict(材料编号="M1", 段号=1, 引句=ORIGINAL)],
        拟议决定=dict(行动="待证" if gap else "请见证人在场", 可改处=[scope]),
        成立条件=dict(必要前提=["双方在场"], 采用子项=list(used)),
        后果与影响范围=dict(影响范围=[scope], 后果="暂停过户"),
        仍缺什么=["缺交接人"] if gap else [],
    )


def result(used=(1, 2)):
    return dict(
        采用的行动="请双方在渡口会面",
        实际用到的子项=list(used),
        所需前提=["双方在场"],
        受影响的计划=["渡口"],
        私有理由="保留此前代价",
        未解事项=[],
    )


def test_case_H10_direct_and_replay(case):
    from novel.planning.design import Design

    splitter, replay, brief, _ = case
    replay.frames = direct(design(1)) + [("P05", choice())]
    plan = splitter.run(11, "会面", brief)
    task = plan.nodes[0].task
    job = Design(splitter, 11, "会面", brief)
    assert job.schedule() == (task,)
    job.execute(task)
    assert not replay.frames and record(splitter, 11)["state"] == "ready"
    hand = job.result()
    assert hand.action == "请见证人在场" and hand.used == (task,)
    assert Design(splitter, 11, "会面", brief).result() == hand
    assert job.schedule() == () and len(replay.calls) == 3


def test_case_H10_merge_only_after_both(case):
    from novel.planning.design import Design

    s, replay, brief, w02 = case
    replay.frames = issue(design(1, op="查证"), design(2, scope="码头")) + [
        ("P05", choice("码头")),
        ("P06", result()),
    ]
    w02.expected = [batch(ok(4, 1, 1, ORIGINAL))]
    plan = s.run(11, "合议", brief)
    proof, individual = plan.nodes
    job = Design(s, 11, "合议", brief)
    assert set(job.schedule()) == {proof.task, individual.task}
    job.execute(individual.task)
    assert job.schedule() == (proof.task,)
    job.execute(proof.task)
    assert not w02.expected and job.schedule() == (plan.merge,)
    job.execute(plan.merge)
    assert not replay.frames
    hand = job.result()
    assert hand.action == "请双方在渡口会面"
    assert set(hand.used) == {proof.task, individual.task}
    assert "保留此前代价" not in repr(hand)


@pytest.mark.parametrize("selected", [True, False])
def test_case_H10_revoke_prunes_actual_dependents(case, selected):
    from novel.planning.design import Design, State

    s, replay, b, _ = case
    replay.frames = issue(design(1), design(2, scope="码头")) + [
        ("P05", choice()),
        ("P05", choice("码头")),
        ("P06", result() if selected else result((2,))),
    ]
    p = s.run(11, "撤回", b)
    versions = {i: str(i) for i in (0, 1, 2)}
    job = Design(s, 11, "撤回", b, read=lambda c, n: State(versions[n.number]))
    first, other = (i.task for i in p.nodes)
    for n in (first, other, p.merge):
        job.execute(n)
    hand = job.result()
    before = record(s, first)["result_ref"]
    versions[1] = "临时撤回"
    if selected:
        with pytest.raises(ValueError, match="expired_design"):
            job.result()
    else:
        assert job.result() == hand
    assert set(job.revoke(first, before)) == ({first, p.merge} if selected else {first})
    assert job.schedule() == (first,)
    replay.frames = [("P05", choice())] + ([("P06", result())] if selected else [])
    job.execute(first)
    if selected:
        job.execute(p.merge)
    assert (hand != job.result()) == selected
    with pytest.raises(ValueError, match="expired_design"):
        job.revoke(first, before)
    assert not replay.frames and record(s, other)["state"] == "done"


@pytest.mark.parametrize("phase", ["design_open", "dispatch", "design_finish"])
def test_case_H10_resume_same_packet(case, phase):
    from novel.core.runtime import Phase
    from novel.planning.design import Design

    s, replay, b, _ = case
    replay.frames = direct(design(1)) + [("P05", choice())]
    n = s.run(11, "恢复", b).nodes[0].task
    clock = replay.runtime.clock

    def interrupt(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == phase:
            raise InterruptedError

    clock.pause = interrupt
    with pytest.raises(InterruptedError):
        Design(s, 11, "恢复", b).execute(n)
    clock.pause = lambda _: None
    clock.seconds += 100
    rebuilt = Design(s, 11, "恢复", b)
    if rebuilt.schedule():
        rebuilt.execute(n)
    assert rebuilt.result().used == (n,)
    assert len(replay.calls) == 3


def test_case_H10_hard_proof_waits(case):
    from dataclasses import replace

    from novel.planning.design import Design
    from tests.test_memory_inquiry import unresolved

    s, replay, b, w02 = case
    b = replace(b, topic=replace(b.topic, hard=True))
    replay.frames = issue(design(1, op="查证"), design(2, after=(1,)))
    w02.expected = [batch(unresolved(4))]
    p = s.run(11, "缺项", b)
    job = Design(s, 11, "缺项", b)
    first = p.nodes[0].task
    job.execute(first)
    assert record(s, first)["state"] == "blocked" and not job.schedule()
    assert job.missing(first) == ("未核实",)
    with pytest.raises(ValueError, match="parent_waiting"):
        job.result()


def test_case_H10_optional_reading_and_design_empty(case):
    from dataclasses import replace

    from novel.planning.design import Design

    s, replay, b, _ = case
    b = replace(b, independent="先在渡口辨认原件。")
    replay.frames = issue(
        design(1, op="学习", optional=True),
        design(2, optional=True),
        design(3, scope="码头", after=(1, 2)),
    ) + [("P05", choice(gap=True)), ("P05", choice("码头")), ("P06", result((3,)))]
    p = s.run(11, "无例", b)
    job = Design(s, 11, "无例", b)
    for n in p.nodes:
        job.execute(n.task)
    assert all(record(s, n.task)["outcome"] == "empty" for n in p.nodes[:2])
    job.execute(p.merge)
    assert job.result().used == (p.nodes[-1].task,)


@pytest.mark.parametrize("fault", ["outside", "evidence", "phantom", "card"])
def test_case_H10_no_unbound_citation_scope_or_card(case, fault):
    from novel.planning.design import Design

    s, replay, b, _ = case
    answer = choice()
    item = design(1)
    if fault == "outside":
        answer["后果与影响范围"]["影响范围"] = ["岸边"]
    elif fault == "evidence":
        answer["本书依据"][0]["引句"] = "交了副本"
    elif fault == "phantom":
        answer["成立条件"]["采用子项"] = [2]
    else:
        item["卡号"] = "S02"
    replay.frames = direct(item) + [("P05", answer)]
    n = s.run(11, "越界", b).nodes[0].task
    job = Design(s, 11, "越界", b)
    with pytest.raises((ValueError, PermissionError)):
        job.execute(n)
    assert record(s, n)["state"] != "done" and record(s, 11)["state"] == "waiting"


def test_case_H10_missing_condition_and_single_correction(case):
    from novel.planning.design import Design, State

    s, replay, b, _ = case
    replay.frames = direct(design(1)) + [("P05", choice(gap=True)), ("P05", choice())]
    n = s.run(11, "待证", b).nodes[0].task
    version = ["原条件"]
    d = Design(s, 11, "待证", b, read=lambda c, node: State(version[0]))
    d.execute(n)
    assert record(s, n)["state"] == "blocked" and not d.schedule()
    assert d.missing(n) == ("缺交接人",)
    with pytest.raises(ValueError):
        d.retry(n)
    version[0] = "已补证"
    d.retry(n)
    d.execute(n)
    assert d.result().used == (n,) and record(s, n)["corrections"] == 1


def test_case_H10_no_implicit_resource_assumption(case):
    from novel.planning.design import Design, State

    s, replay, b, _ = case
    replay.frames = direct(design(1)) + [("P05", choice())]
    n = s.run(11, "资源", b).nodes[0].task
    d = Design(s, 11, "资源", b, read=lambda c, node: State("渡船", resource_bound=True))
    d.execute(n)
    assert record(s, n)["reason"] == "unverified_route"


def test_case_H10_reopened_proof_rechecks_evidence_and_its_successor(case):
    from novel.planning.design import Design, State

    s, replay, b, w02 = case
    replay.frames = issue(design(1, op="查证"), design(2, scope="码头")) + [
        ("P05", choice("码头")),
        ("P06", result()),
        ("P06", result()),
    ]
    w02.expected = [batch(ok(4, 1, 1, ORIGINAL)), batch(ok(4, 1, 1, ORIGINAL))]
    p = s.run(11, "证据更新", b)
    versions = ["旧收据"]
    job = Design(
        s, 11, "证据更新", b, read=lambda c, n: State(versions[0] if n.role == "W02" else "关系")
    )
    proof, idea = (n.task for n in p.nodes)
    for task in (proof, idea, p.merge):
        job.execute(task)
    hand = job.result()
    pin = record(s, proof)["result_ref"]
    versions[0] = "新收据"
    with pytest.raises(ValueError, match="expired_design"):
        job.result()
    job.revoke(proof, pin)
    assert job.schedule() == (proof,)
    job.execute(proof)
    job.execute(p.merge)
    assert job.result().digest != hand.digest
    assert not w02.expected and not replay.frames
    with pytest.raises(ValueError, match="not_ready"):
        job.execute(p.merge)
