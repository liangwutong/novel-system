"""K02. A new volume inherits an actual lock, never a projected ending."""

import pytest

from tests.test_commission_verify import transport
from tests.test_planning_volume import ROLES, draft, review
from tests.test_volume_handoff import (
    CIRCLE,
    PROMISE,
    reply,
    send,
    worker,
)
from tests.test_volume_handoff import approved as approved
from tests.test_volume_handoff import assigned as assigned
from tests.test_volume_handoff import base as base
from tests.test_volume_handoff import closed as closed
from tests.test_volume_handoff import comparison_for as comparison_for
from tests.test_volume_handoff import first_lock as first_lock
from tests.test_volume_handoff import fixture as fixture
from tests.test_volume_handoff import library as library
from tests.test_volume_handoff import opened as opened
from tests.test_volume_handoff import ordinary_first as ordinary_first
from tests.test_volume_handoff import planned as planned
from tests.test_volume_handoff import ready as ready
from tests.test_volume_handoff import released as released
from tests.test_volume_handoff import source as source

pytestmark = pytest.mark.offline


def transition(closed):
    svc = worker(closed)
    assert svc.schedule() == (1,)
    send(closed, svc, 1, reply(svc.unit(1)))
    return svc.adopt()


def next_volume(opened, closed, receipt, client=None):
    api, _, comparison, _ = opened
    run = closed[0]
    return api.NextVolume(
        client or run.gateway, run.store, ROLES, receipt=receipt, comparison=comparison
    )


def proceed(opened, closed, receipt):
    api, _, _, _ = opened
    run, source, _ = closed
    stage = next_volume(opened, closed, receipt)
    assert stage.schedule() == stage.schedule() == (1,)
    data = draft(opened)
    data["真实起点"] = dict(来源="交接", 收据=receipt, 依据记录=[4], 依据原句=[CIRCLE])
    slot = data["近期行动"][0]
    slot["章号"] = 5
    slot["有序行动"][0]["最迟核对处"] = "第5章"
    answer = review(data)
    answer["处理范围"]["适用范围"] = "第2卷"
    for i, role, value in ((1, "P03", data), (2, "P02", answer)):
        assert stage.schedule() == (i,)
        job = stage.job(i)
        assert job.schema.key.card == role
        packet = run.gateway.prepare(job)
        assert CIRCLE in packet.compiled.user and PROMISE in packet.compiled.user
        replay, client = transport(source, i, packet.frozen, value)
        result = next_volume(opened, closed, receipt, client).execute(i)
        assert stage.execute(i) == result
        replay.finish()
    assert stage.status() == "comparison"
    assert stage.candidate().proposal == api.Proposal.model_validate(data)
    return stage.adopt()


@pytest.mark.parametrize("opened,closed", [("later", "debut")], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_K02_debut_visible_after_handoff_without_summary_identity(opened, closed):
    from novel.memory.continuity import read
    from novel.memory.replay import Replay

    run, _, before = closed

    def view(snapshot):
        return run.service.db.read(
            lambda c: read(c, run.store, snapshot, receipt=before.receipt.receipt_id)
        )

    old = view(before.snapshot)
    (witness,) = [
        p for e in old.projection.events if e.chapter == 3 for p in e.parties if p.name == "杜棠"
    ]
    assert witness.role == "感知者" and witness.entity
    handoff = transition(closed)
    adopted = proceed(opened, closed, handoff.receipt_id)
    state = Replay(run.service, run.store).resume()
    assert state.snapshot == adopted.actual and state.stage == "F03"
    now = view(state.snapshot)
    assert now.frames == old.frames
    assert now.visible(witness.entity).known == old.visible(witness.entity).known
    (proof,) = now.visible(witness.entity).events
    assert proof.citation.quote == "杜棠看见了那枚红戳" and proof.citation.source.local_id == 3
    assert proof.citation != now.last.version.locate(1, CIRCLE).unique()
    assert all(
        p.entity == witness.entity
        for e in now.projection.events
        for p in e.parties
        if p.name == "杜棠"
    )


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_K02_new_volume_requires_the_single_verified_handoff(opened, closed):
    from novel.planning.volume import constraints

    api = opened[0]
    run, _, state = closed
    db = run.service.db
    last = state.receipt.receipt_id
    with pytest.raises(ValueError):
        next_volume(opened, closed, last).schedule()
    receipt = transition(closed)
    with pytest.raises(ValueError):
        next_volume(opened, closed, last).schedule()
    stage = next_volume(opened, closed, receipt.receipt_id)
    inputs = stage._inputs()
    assert inputs.window == (5,) and inputs.parent == receipt.successors[0]
    assert inputs.base.problem.last_receipt == last and len(inputs.base.problem.locked) == 4
    assert inputs.required[1].low == inputs.required[1].high == 5
    for start, error in (
        (draft(opened)["真实起点"], "wrong_start"),
        (dict(来源="交接", 收据=last, 依据记录=[4], 依据原句=[CIRCLE]), "wrong_start"),
        (
            dict(来源="交接", 收据=receipt.receipt_id, 依据记录=[4], 依据原句=["船行复航"]),
            "false_start",
        ),
    ):
        proposal = api.Proposal.model_validate(dict(draft(opened), 真实起点=start))
        with pytest.raises(ValueError, match=error):
            db.read(lambda c, proposal=proposal: constraints.build(c, inputs, proposal, 100))
    done = proceed(opened, closed, receipt.receipt_id)
    assert done == stage.adopt() and stage.schedule() == ()
    assert done.actual.last_chapter == 4 and done.actual.memory == state.snapshot.memory
    slot = db.read(lambda c: api.next_chapter(c, done.actual, 5))
    assert slot.volume.index == 2 and slot.start_receipt == last
    assert slot.ending and slot.task == done.successors[0] and slot.requirements == (3,)
    assert slot.volume.proposal.真实起点.收据 == receipt.receipt_id
    point = run.replay.resume()
    assert (point.stage, point.task) == ("F03", slot.task)
    from novel.planning import chapter

    with pytest.raises(ValueError, match="closing_review_required"):
        chapter.ChapterPlan(run.gateway, run.store, {}).schedule()


@pytest.mark.parametrize("gap", [1, 2])
def test_case_K02_prerequisite_at_absolute_seven_or_six(request, monkeypatch, gap):
    """The verified commission supplies the gap. Only locked positions change at rollover."""
    from dataclasses import replace

    from novel.memory.opening import Opening
    from novel.planning import actions, bounds
    from novel.planning.book.protocol import Proposal
    from novel.planning.volume.transition import remaining
    from tests import test_commission_resolve as link
    from tests.test_opening_memory import commission, item
    from tests.test_planning_actions import step
    from tests.test_planning_book import plan

    first = "第8章许川须收到账册。"
    other = "沈禾须取回签条，比许川收到账册至少早" + ("一" if gap == 1 else "两") + "章。"
    records = [
        item(1, 1, first, "许川", "收到账册", "账册", kind="未来硬要求"),
        item(2, 1, other, "沈禾", "取回签条", "签条", kind="未来硬要求"),
        item(1, 2, "许川在码头。", "许川", "位于", "码头"),
    ]
    records[0]["适用时点或章位"]["叙述章位"] = "第8章"
    records[1]["关联事项"] = [
        dict(
            首项="收到账册",
            次项="取回签条",
            关系="差值",
            下界=str(gap),
            上界="无界",
            单位="章",
            启用条件="未说明",
        )
    ]
    group = link.group

    def pair(rows, decision="保持不同"):
        if len(rows) == 2:
            edge = dict(
                来源候选号=2, 事项序号=1, 首项="1", 次项="2", 关系="差值", 时间锚="叙述章位"
            )
            return group(rows, "关联两项要求", relations=[edge])
        return group(rows, decision)

    monkeypatch.setattr(link, "group", pair)
    svc, store = commission(
        request,
        monkeypatch,
        records,
        [link.person(1, "许川"), link.person(2, "沈禾"), link.person(3, "许川", category="事项")],
        "保持不同",
    )
    snap = Opening(svc, store).publish().actual
    take = step("取回", deadline="第10章", result=("取回签条",))
    take.update(行动=dict(简称="取回", 描述="沈禾取回签条"), 依据=["要求2"], 执行者=["实体2"])
    deliver = step("交账", deadline="第10章", result=("收到账册",))
    deliver.update(行动=dict(简称="交账", 描述="许川收到账册"), 依据=["要求1"])
    g = svc.db.read(lambda c: actions.build(c, snap, 1, [take, deliver]))
    due = 8 - gap

    def count(end, got):
        raw = plan()
        first_vol = raw["分卷草案"][0]
        prior = due <= end
        raw["分卷草案"] = [
            dict(first_vol, 末章=end, 关键行动=[take] if prior else []),
            dict(
                first_vol, 首章=end + 1, 末章=12, 关键行动=[deliver] if prior else [take, deliver]
            ),
        ]
        landing = raw["要求落实表"][0]
        raw["要求落实表"] = [
            dict(landing, 要求号=1, 原句=first, 行动="交账", 起章=8, 止章=8, 准备章位=[4]),
            dict(
                landing,
                要求号=2,
                原句=other,
                行动="取回",
                起章=1 if prior else end + 1,
                止章=end if prior else 9,
                准备章位=[] if prior else [4],
            ),
        ]
        p = Proposal.model_validate(raw)
        frozen = replace(snap, last_chapter=end)
        proof = dict(
            counter="正文1", plan=1, actual=[] if not got else [(1, got)], words=[1500] * 12
        )
        return remaining(p, g, dict(chapters=12, target_chars=18000), frozen, proof, "999")

    for end in (6, 7):
        if due > end:
            result = count(end, None)
            assert result.schedule.windows[1] == bounds.Interval(7, 7)
        else:
            with pytest.raises(ValueError, match="global_replan_required"):
                count(end, None)
            result = count(end, due)
            assert result.schedule.forced[1] == due
        assert result.schedule.forced[2] == 8


def fifth(opened, closed):
    """Exercise D11 and D12 against the same Adopted record and the original fourth lock."""
    from novel.planning import chapter
    from tests import test_planning_chapter as preparing
    from tests.test_closing_volume import close_next

    run, source, state = closed
    snapshot, pos = close_next(opened, closed)
    assert snapshot.last_chapter == 4 and pos.start_receipt == state.receipt.receipt_id
    assert run.replay.resume().stage == "P07"
    agent = chapter.ChapterPlan(run.gateway, run.store, preparing.ROLES, comparison=opened[2])
    x = agent._inputs()
    assert x.start == (("Z1", "查清4号船"),) and x.final
    assert x.cue.pin.source.local_id == 4 and x.cue.tail[-1].quote == CIRCLE
    assert len(x.cue.locked) == 4 and x.position.chapter == 5
    proposed = preparing.proposal((pos.volume.proposal.model_dump(),))
    proposed["起点原句"] = [dict(材料号="Z1", 原句="查清4号船")]
    scene = proposed["场次与候选材料编号"][0]
    scene["候选材料号"] = [*scene["候选材料号"], "Z1"]
    reply = preparing.report(proposed)
    reply["处理范围"]["适用范围"] = "第5章"
    for role, value in (("P07", proposed), ("P02", reply)):
        (step,) = agent.schedule()
        job = agent.job(step)
        assert job.schema.key.card == role and job.chapter == 5
        packet = run.gateway.prepare(job)
        assert CIRCLE in packet.compiled.user and "Z1" in packet.compiled.user
        replay, client = transport(source, step, packet.frozen, value)
        chapter.ChapterPlan(client, run.store, preparing.ROLES, comparison=opened[2]).execute(step)
        replay.finish()
    done = agent.adopt()
    assert done == agent.adopt()
    plan = run.service.db.read(lambda c: chapter.results(c, done.actual))
    assert plan.start == ("查清4号船",) and plan.permit
    assert plan.chapter == 5 and plan.start_receipt == pos.start_receipt
    assert plan.position.start_receipt != pos.volume.proposal.真实起点.收据
    point = run.replay.resume()
    assert (point.stage, point.task) == ("P08", plan.task)
    return done.actual, plan


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_K02_restarts_at_the_single_p08_task_after_chapter_adoption(opened, closed):
    from novel.planning import ending

    run, _, state = closed
    snapshot, plan = fifth(opened, closed)
    permit = run.service.db.read(lambda c: ending.active(c, snapshot, plan.permit))
    assert (permit.chapter, permit.start_receipt) == (5, state.receipt.receipt_id)
    assert permit.version == plan.version and run.replay.resume().task == plan.task
    from dataclasses import replace

    from novel.writing.release.projection import _render, project

    with pytest.raises(ValueError, match="continuation_scope"):
        run.service.db.read(lambda c: project(c, run.store, snapshot, replace(plan, permit=None)))
    with pytest.raises(ValueError, match="continuation_scope"):
        run.service.db.read(
            lambda c: _render(
                c,
                run.store,
                snapshot,
                plan,
                plan.proposal.场次与候选材料编号[0],
                plan.task,
                None,
                trial=True,
            )
        )


def ready_fifth(opened, closed):
    from novel.writing.release import Release
    from tests import test_release as public

    snapshot, plan = fifth(opened, closed)
    assigned = Release, closed[1], snapshot, plan
    task = {"给主笔的任务": public.PUBLIC.replace("沈禾持有原账册", "查清4号船")}
    for role, answer in (("P08", task), ("W01", public.PASS)):
        prepare = public.prepare(assigned)
        job = prepare.job()
        assert job.schema.key.card == role and job.chapter == 5
        packet = prepare.gateway.prepare(job)
        if role == "P08":
            assert "查清4号船" in packet.compiled.user and CIRCLE not in packet.compiled.user
        replay, _ = transport(assigned[1], job.step, packet.frozen, answer)
        public.prepare(assigned, replay).execute()
        replay.finish()
    target = public.prepare(assigned).draft().job
    text = "".join(x.text for x in target.blocks)
    assert target.blocks[-1].text == "查清4号船" and target.blocks[-1].slot == "接缝"
    assert all(q not in text for q in (CIRCLE, PROMISE, "船主等着结账", "交接收据"))
    return assigned


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_K02_fifth_position_is_one_pinned_scene_after_the_handoff(opened, closed):
    from novel.planning import ending
    from tests import test_release as public

    assigned = ready_fifth(opened, closed)
    _, (_, service, _, _), snapshot, plan = assigned
    service.db.write(lambda c: ending.revoke(c, snapshot, plan.permit))
    with pytest.raises(ValueError, match="inactive_permit"):
        public.prepare(assigned).draft()


@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.usefixtures("released")
def test_case_K02_continue_after_handoff_and_review_stops_at_terminal_assignment(opened, closed):
    from novel.planning import chapter
    from novel.workflow.continue_book.run import Continuation
    from tests import test_planning_chapter as preparing
    from tests.test_closing_volume import close_next
    from tests.test_continue_runner import Stream

    previous, (cfg, svc, store, _), state = closed
    assert previous.run(boundary=True).stage == "F02"
    _, slot = close_next(opened, closed)
    proposed = preparing.proposal((slot.volume.proposal.model_dump(),))
    proposed["起点原句"] = [dict(材料号="Z1", 原句="查清4号船")]
    first = proposed["场次与候选材料编号"][0]
    first["候选材料号"] = [*first["候选材料号"], "Z1"]
    reply = preparing.report(proposed)
    reply["处理范围"]["适用范围"] = "第5章"
    script = Stream(cfg, svc)
    script.store = store
    script.expect("P07", "main", proposed, "Z1", CIRCLE)
    script.expect("P02", "chapter", reply, "Z1", CIRCLE)

    def resume():
        return Continuation(
            script.gateway(),
            store,
            previous.receivers,
            previous.comparison,
            policy=previous.policy,
            against=previous.against,
        ).run(through=5, boundary=True)

    resumed = resume()
    assert resumed.stage == "P08" and resumed.receipt == state.receipt
    plan = svc.db.read(lambda c: chapter.results(c, resumed.snapshot))
    assert (
        plan.permit and plan.task == resumed.task and plan.start_receipt == state.receipt.receipt_id
    )
    assert resumed.snapshot.last_chapter == 4
    assert resume().task == resumed.task
    assert not script.queue and [k[0] for k, _, _ in script.calls] == ["P07", "P02"]
