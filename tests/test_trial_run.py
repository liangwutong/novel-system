"""J07. Restart in a fresh gateway between independent versions of the same commission."""

import pytest

from novel.core.material import MaterialError
from novel.planning.trial import Trials
from tests import test_release as public
from tests import test_trials as demo
from tests.test_continue_runner import Stream
from tests.test_review_flow import WHO
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]
A = "蓝布角上沾着半枚雪花。沈禾查清1号船。\n她拢着袖子目送渡船。"
B = "艄公冲着缆绳努嘴。沈禾对着绳结查清1号船。\n沈禾在石阶上目送渡船。"
MESSAGE = "从沈禾持有原账册。接起，跟随沈禾，当着许川查验名册、查清1号船，写到目送渡船。"


def prepare(opened, frozen=False):
    if frozen:
        flow, script, data = demo.commission(opened, trial=True)
        script.expect("A02", "main", demo.vote("交章内试写", stop="目送渡船"))
    else:
        flow, script, data = demo.opening(opened)
    raw, other = demo.variants(data)
    script.expect("P07", "trial", raw)
    script.expect("P02", "pair", demo.reply(data, other))
    job = Trials(flow)
    assert job.review().status == "ready"
    return job, script


class BranchStream(Stream):
    def __call__(self, raw, **kwargs):
        from tests.integration.learning.replay import Script

        if self.queue[0][0] == ("V02", "trial"):
            return Script.__call__(self, raw, **kwargs)
        return super().__call__(raw, **kwargs)


def runner(job, old, **options):
    from novel.writing.trials import TrialRun

    tape = BranchStream(old.cfg, old.service)
    gw = tape.gateway()
    return TrialRun(job, gw, dict(public.ROLES, V02=WHO), **options), tape


def expect(tape, text):
    tape.expect("P08", "trial", dict(给主笔的任务=MESSAGE))
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "trial", text)


@pytest.mark.parametrize("frozen", [False, True])
def test_case_J07_separate_trials_restart_after_the_first_without_resending(opened, frozen):
    job, old = prepare(opened, frozen)
    first, tape = runner(job, old)
    expect(tape, A)
    a = first.step()
    assert not tape.queue and a.text == A and a.report.status == "clear"
    recovered, two = runner(job, old)
    expect(two, B)
    result = recovered.run()
    assert result.status == "compare" and not two.queue
    left, right = result.entries
    assert left.text == A and right.text == B and left.branch != right.branch
    assert left.packet != right.packet and right.report.status == "clear"
    assert len(two.calls) == len(tape.calls) == 3
    assert all("半枚雪花" not in prompt for _, prompt, _ in two.calls)
    assert all("向艄公核对船号" not in msg for _, msg, _ in tape.calls)
    assert "向艄公核对船号" in two.calls[-1][1]
    again, _ = runner(job, old)
    assert again.run().digest == result.digest
    assert not job.p._adoption()
    assert job.p.gateway.committer.current() == job.flow.snap

    def isolated(c):
        assert (
            c.execute("SELECT count(*) FROM writing_candidates WHERE mode='trial'").fetchone()[0]
            == 2
        )
        assert not c.execute("SELECT 1 FROM candidate_handoffs").fetchone()
        assert not c.execute("SELECT 1 FROM chapters").fetchone()
        assert not c.execute(
            "SELECT 1 FROM dependencies d JOIN tasks t ON d.prerequisite=t.task_id WHERE t.kind='trial'"
        ).fetchone()

    job.db.read(isolated)


def test_case_J07_no_one_sided_permission_in_a_frozen_trial(opened):
    job, old = prepare(opened, True)
    with pytest.raises(MaterialError, match="frozen_trial"):
        runner(job, old, examples={"乙": object()})[0].step()
    assert not job.db.read(lambda c: c.execute("SELECT 1 FROM trial_writes").fetchone())


def test_case_J07_hard_gap_suspends_pair_without_fallback_or_voice(opened):
    job, old = prepare(opened, True)
    work, tape = runner(job, old)
    tape.expect("P08", "trial", dict(材料不足=True, 缺项=["渡船的可见标记尚无依据。"]))
    assert work.run().status == "recheck"
    assert runner(job, old)[0].run().status == "recheck"
    assert len(tape.calls) == 1
    assert not job.db.read(lambda c: c.execute("SELECT 1 FROM writing_candidates").fetchone())


def test_case_J07_second_review_durable_even_before_writer_starts(opened):
    from novel.core.runtime import Phase

    job, old = prepare(opened, True)
    work, tape = runner(job, old)
    expect(tape, A)
    expect(tape, B)
    clock = old.service.runtime.clock

    def interrupt(event):
        if (
            event.phase == Phase.AFTER_COMMIT
            and event.key.operation == "dispatch"
            and len(tape.calls) == 5
        ):
            raise InterruptedError("second_approval")

    clock.pause = interrupt
    try:
        with pytest.raises(InterruptedError, match="second_approval"):
            work.run()
    finally:
        clock.pause = lambda _: None
    assert tape.calls[-1][0] == ("W01", "main")
    with pytest.raises(MaterialError, match="trial_changed"):
        runner(job, old, moment=9)[0].run()
    recovered, fresh = runner(job, old)
    fresh.expect("W04", "trial", B)
    result = recovered.run()
    assert result.status == "compare" and len(fresh.calls) == 1
    assert A not in fresh.calls[0][1] and result.entries[0].text == A


def reject(tape):
    def item(i, paragraph, quote):
        return dict(
            项号=i,
            范围=[1, 2],
            原句=[dict(材料别号="本稿", 段号=paragraph, 引句=quote)],
            依据=[dict(类型="依据", 编号=i)],
            理由="核对原文",
            待查处=[],
            失效前提=[],
        )

    rows = [
        dict(item(1, 2, "目送渡船"), 判定="通过", 阅读疑点="无"),
        dict(
            item(2, 1, "准备查清1号船"),
            判定="返修正文",
            已查范围=[1, 2],
            欠缺条件="未完成",
            最小范围=[1],
            通过条件="完成查验",
        ),
    ]
    tape.expect("V02", "trial", dict(覆盖=[1, 2], 逐项裁定=rows, 重大首次披露=False))


@pytest.mark.parametrize("both", [False, True])
def test_case_J07_keep_only_a_valid_branch_or_return_for_recheck(opened, both):
    job, old = prepare(opened)
    work, tape = runner(job, old)
    expect(tape, A.replace("查清", "准备查清"))
    reject(tape)
    expect(tape, B.replace("查清", "准备查清") if both else B)
    if both:
        reject(tape)
    result = work.run()
    assert result.status == ("recheck" if both else "single")
    assert [e.text for e in result.eligible] == ([] if both else [B])
    assert not tape.queue and not job.p._adoption()
    again, empty = runner(job, old)
    assert again.run().digest == result.digest and not empty.calls


def test_case_J07_opening_keeps_the_registered_first_version_independent(opened):
    job, old = prepare(opened)
    work, tape = runner(job, old, examples={job.review().branches[0].alias: object()})
    with pytest.raises(MaterialError, match="wrong_trial_branch"):
        work.run()
    assert not tape.calls and not job.db.read(
        lambda c: c.execute("SELECT 1 FROM trial_writes").fetchone()
    )


@pytest.mark.parametrize("both", [False, True])
def test_case_J07_malformed_prose_is_not_a_hidden_third_attempt(opened, both):
    job, old = prepare(opened)
    work, tape = runner(job, old)
    expect(tape, "正文：" + A)
    expect(tape, ("正文：" if both else "") + B)
    result = work.run()
    assert result.status == ("recheck" if both else "single")
    assert not tape.queue and len(tape.calls) == 6
    assert [e.text for e in result.eligible] == ([] if both else [B])
    assert len(result.entries) == (0 if both else 1)
    second, empty = runner(job, old)
    assert second.run() == result and not empty.calls
    assert (
        job.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM tasks WHERE kind='trial' AND state='done' AND outcome='empty'"
            ).fetchone()[0]
        )
        == 1 + both
    )


def test_case_J07_lost_second_reply_neither_selects_first_nor_reissues(opened):
    from novel.core.runtime import Phase

    job, old = prepare(opened)
    work, tape = runner(job, old)
    expect(tape, A)
    expect(tape, B)
    clock = old.service.runtime.clock

    def lose(event):
        if event.phase == Phase.AFTER_SEND and len(tape.calls) == 6:
            raise InterruptedError("lost_reply")

    clock.pause = lose
    try:
        with pytest.raises(InterruptedError, match="lost_reply"):
            work.run()
    finally:
        clock.pause = lambda _: None
    assert not tape.queue
    recovered, empty = runner(job, old)
    result = recovered.run()
    assert (result.status, result.reason, result.digest) == ("pending", "reconcile", "")
    assert (
        not result.eligible
        and len(result.entries) == 1
        and not empty.calls
        and not job.p._adoption()
    )
    assert (
        job.db.read(
            lambda c: c.execute("SELECT count(*) FROM task_calls WHERE state='unknown'").fetchone()[
                0
            ]
        )
        == 1
    )
