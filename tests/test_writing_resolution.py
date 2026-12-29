"""J04. Ordinary nonterminal chapter and actual pre-writing release path."""

from dataclasses import replace

import pytest

from novel.writing import questions as q
from novel.writing.dispatch import Dispatch, Grant
from tests import test_draft as draft
from tests import test_release as public
from tests import test_review_flow as flow
from tests import test_writer_examples as examples
from tests.integration.learning.replay import Script
from tests.test_decision import citation, recall
from tests.test_gateway_approval import claim
from tests.test_planning_chapter import prepared as prepared
from tests.test_preflight_ordinary import assigned as assigned
from tests.test_preflight_ordinary import base as base
from tests.test_preflight_ordinary import comparison_for as comparison_for
from tests.test_preflight_ordinary import fixture as fixture
from tests.test_preflight_ordinary import opened as opened
from tests.test_preflight_ordinary import planned as planned
from tests.test_preflight_ordinary import ready as ready
from tests.test_preflight_ordinary import released as released
from tests.test_preflight_ordinary import source as source
from tests.test_resolution_planning import approved as approved
from tests.test_transfer import action
from tests.test_writer_examples import channel as channel
from tests.test_writing_dispatch import states

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]
LINE = "沈禾翻开原账册，当着许川的面查验名册，查清1号船已靠过岸，便站在渡口目送渡船。"


def ready_unit(assigned):
    api, (cfg, svc, store, _), s, plan = assigned
    assert not plan.permit and not plan.position.ending
    public.send(assigned, "P08", draft.TASK)
    script = Script(cfg, svc)
    run = api(script.gateway(), store, public.ROLES, s)
    review = run.job()
    lease = claim(run.gateway, review.request.task_id)
    access = q.Access("沈禾", ("提请规划", "补查前情", "请求范例", "退回任务"), "核1")
    signals = tuple(
        q.Signal(
            q.Event("称谓歧义", 1, 1, i),
            1,
            category,
            "原账册",
            focus,
            "查清1号船",
            (1,),
            access,
            new_setting=i == 1,
        )
        for i, (category, focus) in enumerate(
            (
                ("范围争议", "查验名册"),
                ("前情疑点", "沈禾"),
                ("前情疑点", "许川"),
                ("写法选择", "目送渡船"),
            ),
            1,
        )
    )
    facts = q.Inputs((1,), 1, "已核", "无须学习", signals, reads=1, examples=1)
    return run, script, review, lease, facts, [Grant("2" * 64)]


def pick(assigned, action):
    from novel.writing.resolution import Resolution

    run, script, job, lease, facts, grant = ready_unit(assigned)
    batch = q.freeze(run.gateway, job, lease, facts)
    script.expect(
        "W01", "combined", dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    )
    batch.prepare(run.gateway, job).submit(run.gateway, lease)
    plan, _, old, style = batch.items
    value = {
        "可以执笔": dict(决定="可以执笔"),
        "补查前情": recall(old),
        "请求范例": dict(
            决定="请求范例",
            目标问题号=style.alias,
            原打算=style.effect,
            可变处=style.focus,
            阅读问题=style.question,
        ),
        "提请规划": dict(
            决定="提请规划",
            目标问题号=plan.alias,
            设定=plan.focus,
            影响=plan.effect,
            能否绕开=False,
        ),
        "退回任务": dict(
            决定="退回任务",
            目标问题号="本次任务",
            退回原因="要求不清",
            依据=[citation("公开任务1", "查验名册")],
        ),
    }[action]
    script.expect("W03", "main", value)
    work = Dispatch(run.gateway, batch, lambda c: grant[0])
    work.submit(claim(run.gateway, batch.decision.request.task_id))
    return Resolution(work, job), run, script, grant


def test_case_J04_direct_once_and_ordinary_chapter(assigned, monkeypatch):
    unit, run, script, grant = pick(assigned, "可以执笔")
    assert unit.run().status == "W04" and unit.run().status == "W04"
    assert set(states(unit.work).values()) == {"未采用"}
    assert len(script.calls) == 2
    packet = unit.review.review_items[0][1]
    monkeypatch.setattr(draft, "PROSE", LINE)
    gw, tape = examples._story(assigned, packet, None)
    current = type(run)(gw, run.store, run.receivers, run.snapshot, resolution=unit)
    from novel.writing.draft import DraftRun

    assert DraftRun(current).execute().text == LINE
    tape.finish()
    reviewed(assigned)
    assert sorted(count(run)) == DIRECT


@pytest.mark.parametrize("choice", ["提请规划", "退回任务"])
def test_case_J04_original_stops_until_the_issuing_planner_rules(assigned, choice):
    unit, run, _, grant = pick(assigned, choice)
    outcome = unit.run()
    assert outcome.status == "P07" and outcome == unit.run()
    assert (unit.work.current().question_id is None) == (choice == "退回任务")
    with pytest.raises(ValueError):
        public.prepare(assigned, resolution=unit).draft()
    grant[0] = None
    with pytest.raises(ValueError):
        unit.run()


def reviewed(assigned):
    evt = action(LINE, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    flow.pickup.send(flow.extract, assigned, 1, flow.pickup.answer(evt))
    flow.pickup.agent(flow.extract, assigned).result()
    audit = flow.audit(assigned)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    call = audit.gateway.prepare(audit.job(1)).frozen
    replay, gw = flow.pickup.transport(assigned[1], 1, call, flow.samples.comparison(packet))
    flow.audit(assigned, gw).execute(1)
    replay.finish()
    result = audit.result()
    assert result.passed
    return result


def count(book):
    return book.db.read(
        lambda c: [
            k
            for (k,) in c.execute("""SELECT json_extract(metadata,'$.key.card') AS card
        FROM dispatch_replies WHERE status='accepted' AND task_id >= (
            SELECT min(task_id) FROM dispatch_replies WHERE json_extract(metadata,'$.key.card')='P07'
        ) ORDER BY task_id""")
        ]
    )


DIRECT = sorted(["P07", "P02", "P08", "W01", "W03", "W04", "V01", "V02"])


@pytest.fixture
def queried(assigned):
    from novel.core.rights import Receiver
    from novel.learning.question import Desk
    from novel.writing.examples import Examples

    unit, run, script, _ = pick(assigned, "请求范例")
    run.examples = Examples(
        Desk(
            run.gateway,
            run.gateway,
            lambda _: examples.PERMIT,
            Receiver("L04", "deepseek", "cn", 0, False, False),
            public.REVIEWER,
        )
    )
    value = examples.short.recall().question.model_dump()
    value["需读范围"]["粒度"] = "场景"
    script.expect("L04", "main", value, "目送渡船")
    script.expect("W01", "main", public.PASS, "本地作品学习服务")
    outcome = unit.run(run)
    assert outcome.status == "L05" and outcome.raw and "沈禾" not in outcome.raw.decode()
    run.resolution = unit
    return run, script, outcome.raw


def test_case_J04_short_example_is_reapproved_and_measured(queried, channel, assigned, monkeypatch):
    from novel.writing.draft import DraftRun
    from novel.writing.resolution import history

    unit = queried[0].resolution
    resume, script, learning, reader, _ = channel
    run = resume()
    run.resolution = unit
    run.history = history(unit.work)
    script.expect("W01", "main", public.PASS, examples.short.TEXT[0])
    assert unit.run(run).status == "W04"
    draft_job = run.draft().job
    packet = run.gateway.prepare_target(draft_job)
    assert packet.frozen.fingerprint != unit.work.batch.writer_packet
    assert packet.compiled.reading and packet.compiled.template.parts == ("B02", "W04", "L08")
    assert len(learning.tape.calls) == 2
    monkeypatch.setattr(draft, "PROSE", LINE)
    gw, tape = examples._story(assigned, packet, reader)
    current = resume(gw)
    current.resolution = unit
    current.history = run.history
    candidate = DraftRun(current).execute()
    assert candidate.text == LINE
    tape.finish()
    reviewed(assigned)
    # The same authorized packet can be reconstructed for a later revision after handoff.
    plan, view, row, _ = current.db.read(lambda c: current.restore(c, candidate.parent))
    assert current._draft(plan, view, row).fingerprint == packet.frozen.fingerprint
    assert sorted(count(run)) == sorted([*DIRECT, "W01", "W01", "L04"])
    assert len(count(run)) + len(learning.tape.calls) == 13


def test_case_J04_absent_original_is_not_a_reading(assigned):
    unit, run, script, _ = pick(assigned, "补查前情")
    result = unit.run()
    assert result.status == "W04" and states(unit.work)[result.question] == "未采用"
    assert result == unit.run()
    assert len(script.calls) == 2
    assert (
        public.prepare(assigned, resolution=unit).draft().fingerprint
        == unit.work.batch.writer_packet
    )


def test_case_J04_revoked_before_a_write_and_required_gap(assigned):
    run, script, job, lease, signals, _ = ready_unit(assigned)
    with pytest.raises(ValueError, match="required_evidence"):
        q.freeze(run.gateway, job, lease, replace(signals, hard="缺项"))
    assert not script.calls


def test_case_J04_old_joint_grant_is_not_usable_after_withdrawal(assigned):
    from novel.writing.draft import DraftRun

    unit, run, script, grant = pick(assigned, "可以执笔")
    assert unit.run().status == "W04"
    grant[0] = None
    with pytest.raises(ValueError, match="writing_revoked"):
        DraftRun(public.prepare(assigned, resolution=unit)).execute()
    assert not run.service.latest(unit.writer.request.task_id)


def test_case_J04_hard_look_up_blocks_the_same_approved_draft(assigned):
    from novel.core.rights import Receiver
    from novel.learning.question import Desk
    from novel.writing.examples import Examples

    unit, run, script, _ = pick(assigned, "请求范例")
    run.examples = Examples(
        Desk(
            run.gateway,
            run.gateway,
            lambda _: examples.PERMIT,
            Receiver("L04", "deepseek", "cn", 0, False, False),
            public.REVIEWER,
        )
    )
    script.expect("L04", "main", dict(决定="先查本书", 对象="账册", 问题="账册是否已归还？"))
    result = unit.run(run)
    assert result.status == "held" and states(unit.work)[result.question] == "待复核"
    with pytest.raises(ValueError, match="pending_resolution"):
        public.prepare(assigned, resolution=unit).draft()


def preflight(assigned, library, unit, run, result):
    from novel.writing.resolution import committed

    draft = result.aggregate.candidate

    def verify(c):
        plan, _, step, _ = run.restore(c, draft.parent)
        return committed(c, run, plan, step, draft.manifest["calls"][0]["packet"])

    assert run.db.read(verify) == unit.work.batch.packet

    from novel.commit.preflight import Preflight
    from novel.verify import overlap, review
    from tests import test_terminal_flow as terminal

    probe = terminal.compare.run(overlap, assigned, library, effective=review.assessed)
    report = probe.run()
    assert report.passed
    head = terminal.named(assigned[1], assigned[2], draft.version.text.sha256)
    gate = Preflight(run, probe, report, head)
    accepted = gate.prepare("待决核毕")
    assert accepted.status == "可行" and gate.confirm(accepted.request).candidate == draft
    assert run.db.read(lambda c: gate.fence(c, accepted.request)).candidate == draft
    unit.work.invalidate()
    with pytest.raises((ValueError, PermissionError)):
        gate.confirm(accepted.request)


def test_case_J04_continuation_and_revision_receive_the_actual_prior_W03(assigned):
    from functools import partial

    from novel.verify.revise import writer

    unit, run, _, _ = pick(assigned, "可以执笔")
    assert unit.run().status == "W04"
    api, *rest = assigned
    current = (partial(api, resolution=unit), *rest)
    first = public.prepare(current).draft()
    draft.write(current, "沈禾还未", "length")
    approval = draft.review(current)
    expected = (unit.work.batch.packet, first.fingerprint)
    assert tuple(b.reason for b in approval.blocks[6:]) == expected
    draft.write(current, LINE)
    handoff = draft.start(current).result()
    assert handoff.text == LINE
    history = writer.history(public.prepare(current), first, handoff)
    assert tuple(b.reason for b in history) == (*expected, handoff.manifest["calls"][1]["packet"])


def test_case_J04_revision_rejects_examples_and_returns_to_V02(assigned):
    from novel.gateway.schema import ReplySchema
    from novel.prompts import RoundKey
    from novel.writing.resolution import Resolution

    run, script, job, lease, facts, _ = ready_unit(assigned)
    writer = job.review_items[0][0]
    revised = replace(
        writer,
        schema=ReplySchema(RoundKey("V04")),
        receiver=replace(writer.receiver, role="V04"),
        blocks=tuple(
            replace(writer.blocks[0], slot=name)
            for name in ("问题", "视角", "修改范围", "通过条件", "待换原文或原意", "接缝")
        ),
    )
    review = run.gateway.approval.prepare(
        run.gateway, job.request, (revised,), limits=job.blocks[4], basis=job.blocks[5]
    ).job
    boundary = replace(facts.signals[0], source=q.Event("修订接缝", 1, 1, 1), new_setting=False)
    batch = q.freeze(
        run.gateway, review, lease, replace(facts, signals=(boundary, facts.signals[-1]))
    )
    assert len(batch.items) == 1 and batch.items[0].actions == ("退回任务",)
    script.expect(
        "W01", "combined", dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    )
    batch.prepare(run.gateway, review).submit(run.gateway, lease)
    answer = dict(
        决定="退回任务",
        目标问题号="本次任务",
        退回原因="越过停点",
        依据=[citation("公开任务1", "查验名册")],
    )
    script.expect("W03", "revision", answer)
    work = Dispatch(run.gateway, batch, lambda c: Grant("3" * 64))
    work.submit(claim(run.gateway, batch.decision.request.task_id))
    result = Resolution(work, review).run()
    assert result.status == "V02" and result.question is None and result.task
    assert not run.service.latest(revised.request.task_id)


def test_case_J04_cannot_omit_the_live_decision_at_the_draft_boundary(assigned):
    from novel.writing.draft import DraftRun

    unit, run, script, _ = pick(assigned, "可以执笔")
    assert unit.run().status == "W04"
    with pytest.raises(ValueError, match="missing_resolution"):
        DraftRun(public.prepare(assigned)).job()
    assert not run.service.latest(unit.writer.request.task_id)


def test_case_J04_empty_optional_slate_no_extra_decision(assigned):
    from novel.writing.draft import DraftRun

    run, script, job, lease, data, _ = ready_unit(assigned)
    batch = q.freeze(run.gateway, job, lease, replace(data, signals=()))
    assert batch.decision is None
    script.expect("W01", "main", public.PASS)
    batch.prepare(run.gateway, job).submit(run.gateway, lease)
    assert run.gateway.prepare_target(DraftRun(run).job()).frozen.fingerprint == batch.writer_packet
    assert len(script.calls) == 1


def test_case_J04_approval_without_pending_slate_cannot_be_used(approved):
    from novel.writing.draft import DraftRun

    api, (cfg, svc, store, _), snap, _ = approved
    script = Script(cfg, svc)
    run = api(script.gateway(), store, public.ROLES, snap, allow_questions=True)
    assert run.enable_questions()
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。"
        ),
    )
    run.execute()
    # Even an independent approval for the exact W04 cannot replace the missing J01 map.
    job = run.job()
    script.expect("W01", "main", public.PASS)
    review = run.gateway.approval.prepare(
        run.gateway,
        job.request,
        (job.review_items[0][0],),
        limits=job.blocks[4],
        basis=job.blocks[5],
    )
    review.submit(run.gateway, claim(run.gateway, job.request.task_id))
    with pytest.raises(ValueError, match="missing_question_batch"):
        DraftRun(run).job()
