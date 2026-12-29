"""J08. Verify the two trial releases, an isolated W05 and a signed D12 choice."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from novel.writing.release import Release
from tests import test_trial_run as demo
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = demo.pytestmark


def _pair(opened, *, prefix=False, frozen=False):
    from novel.writing.select import Selection

    if prefix:
        from tests import test_trial_prefix

        trial, old = test_trial_prefix.prepare(opened)
    else:
        trial, old = demo.prepare(opened, frozen)
    work, tape = demo.runner(trial, old)
    demo.expect(tape, demo.A)
    demo.expect(tape, demo.B)
    selector = Selection(work)
    order = selector.order()
    registered = tuple(p.branch for p in trial.review().branches)
    assert set(order) == set(registered)
    quotes = dict(zip(registered, ("蓝布角", "艄公"), strict=True))
    answer = dict(
        甲引句=quotes[order[0]], 乙引句=quotes[order[1]], 决定性差别="乙的停顿与手势相连。"
    )
    return selector, tape, order, registered, answer


def _inspect(selector, receipt, expected):
    from novel.writing.select.evidence import chosen, restore

    w = selector.work
    f = w.flow
    release = Release(w.gateway, f.plan.store, w.receivers, receipt.actual)

    def inspect(c):
        row = selector._row(c)
        assert row["branch"] == expected
        m = chosen(c, f.b, row["writer"])
        plan, view, step, key = restore(c, release, m)
        assert plan.receipt == str(receipt.receipt_id) and plan.branch == expected
        assert view.stop == "目送渡船" and step["writer"] == m["writer"] and key == m["context"]
        assert graph.current(c, f.b, plan.task)["reason"] == "trial_handoff"
        assert not c.execute("SELECT 1 FROM candidate_handoffs").fetchone()
        assert not c.execute("SELECT 1 FROM chapters").fetchone()
        assert not c.execute(
            "SELECT 1 FROM dependencies d JOIN tasks t ON t.task_id=d.prerequisite AND t.kind='trial'"
        ).fetchone()
        with pytest.raises(MaterialError, match="changed_selection"):
            restore(c, release, dict(m, assignment="0" * 64))
        other = c.execute(
            "SELECT task_id FROM writing_candidates WHERE task_id<>?", (row["writer"],)
        ).fetchone()
        if other:
            with pytest.raises(MaterialError, match="trial_not_selected"):
                chosen(c, f.b, other[0])
        return plan, m

    return f.db.read(inspect)


@pytest.mark.parametrize("frozen", [False, True])
def test_case_J08_two_real_texts_one_winner_and_no_writing_memory(opened, frozen):
    from novel.writing.select import Selection

    selector, tape, order, _, answer = _pair(opened, frozen=frozen)
    tape.expect("W01", "main", demo.public.PASS)
    tape.expect("W05", "trial", dict(answer, 决定="乙"))
    preferred = selector.choose()
    assert preferred.branch == order[1] and not tape.queue
    assert [k[0] for k, _, _ in tape.calls] == ["P08", "W01", "W04"] * 2 + ["W01", "W05"]
    user = tape.calls[-1][1]
    assert "沈禾" in user and "蓝布角" in user and "艄公" in user
    assert not any(s in user for s in (*order, "W04", "预登记", "向艄公核对船号", "原案"))
    # A new gateway reopens the completed W01/W05, without a fresh coin or a new writer.
    new, empty = demo.runner(selector.work.trials, tape)
    restarted = Selection(new)
    receipt = restarted.adopt()
    assert receipt == restarted.adopt() and not empty.calls
    plan, m = _inspect(restarted, receipt, preferred.branch)
    assert m["writer"] == preferred.report.draft.job.request.task_id and plan.version > 0


def test_case_J08_tie_keeps_prior_branch_and_stops_at_the_same_prefix(opened, monkeypatch):
    selector, tape, _, registered, answer = _pair(opened, prefix=True)
    _, _, job = selector._freeze(selector.work.run())
    with monkeypatch.context() as scope:
        scope.setattr(selector.gateway, "config", replace(selector.gateway.config, replay=False))
        with pytest.raises(DispatchError, match="trial_selection_replay_only"):
            selector.gateway.prepare(job)
    assert len(tape.calls) == 6
    tape.expect("W01", "main", demo.public.PASS)
    tape.expect("W05", "trial", dict(answer, 决定="均可", 决定性差别="两种手势皆可承接上文。"))
    receipt = selector.adopt()
    plan, m = _inspect(selector, receipt, registered[0])
    assert m["last_scene"] == 1 and len(plan.proposal.场次与候选材料编号) == 2
    assert "追问开船" not in tape.calls[-1][1]


def test_case_J08_only_one_clear_no_anonymous_vote(opened):
    from novel.writing.select import Selection

    trial, old = demo.prepare(opened)
    work, tape = demo.runner(trial, old)
    demo.expect(tape, "正文：" + demo.A)
    demo.expect(tape, demo.B)
    preferred = trial.review().branches[1].branch
    selector = Selection(work)
    receipt = selector.adopt()
    _inspect(selector, receipt, preferred)
    assert len(tape.calls) == 6
    assert not trial.db.read(selector._row)["ballot"]


def test_case_J08_dispute_sends_only_one_side_to_v02(opened):
    selector, tape, order, _, answer = _pair(opened)
    tape.expect("W01", "main", demo.public.PASS)
    tape.expect("W05", "trial", dict(answer, 决定="需复核", 争议位置="甲"))
    rows = []
    for n, quote in enumerate(("目送渡船", answer["甲引句"]), 1):
        row = dict(
            项号=n,
            范围=[1, 2],
            依据=[dict(类型="依据", 编号=n)],
            理由="核对本稿",
            待查处=[],
            失效前提=[],
            原句=[dict(材料别号="本稿", 段号=3 - n, 引句=quote)],
        )
        if n == 1:
            row.update(判定="通过", 阅读疑点="无")
        else:
            row.update(
                判定="返修正文",
                已查范围=[1, 2],
                最小范围=[1],
                欠缺条件="核实说话人",
                通过条件="确为目击",
            )
        rows.append(row)
    tape.expect("V02", "trial", dict(覆盖=[1, 2], 逐项裁定=rows, 重大首次披露=False))
    receipt = selector.adopt()
    _inspect(selector, receipt, order[1])
    key, text, _ = tape.calls[-1]
    assert key == ("V02", "trial") and answer["甲引句"] in text and answer["乙引句"] not in text


def test_case_J08_order_controls_quote_mapping_not_winner(opened):
    from novel.writing.select.protocol import ANSWER, decide

    first = ANSWER.validate_python(
        dict(甲引句="蓝布角", 乙引句="艄公", 决定="甲", 决定性差别="原句前后呼应。")
    )
    second = ANSWER.validate_python(
        dict(甲引句="艄公", 乙引句="蓝布角", 决定="乙", 决定性差别="原句前后呼应。")
    )
    pair = (demo.A, demo.B)
    assert decide(first, pair, reverse=second) == 0
    assert decide(first, pair, reverse=second.model_copy(update=dict(决定="甲"))) == "tie"
    with pytest.raises(ValueError, match="wrong_trial_quote"):
        decide(second, pair)
    with pytest.raises(ValueError, match="wrong_trial_quote"):
        decide(first, (demo.A + "蓝布角", demo.B))
    with pytest.raises(ValueError):
        ANSWER.validate_python(dict(first.model_dump(), 拼稿="另写一段。"))


def test_case_J08_no_eligible_text_never_falls_back_to_either_one(opened):
    from novel.writing.select import Selection

    trial, old = demo.prepare(opened)
    work, tape = demo.runner(trial, old)
    for text in (demo.A, demo.B):
        demo.expect(tape, "正文：" + text)
    selector = Selection(work)
    with pytest.raises(MaterialError, match="no_trial_available"):
        selector.adopt()
    assert len(tape.calls) == 6 and not trial.db.read(selector._row) and not trial.p._adoption()


@pytest.fixture
def scoped_start(monkeypatch):
    """The second opening sentence is a planner-only fact until P02 checks this scene."""
    from tests import test_planning_chapter as chapter
    from tests import test_planning_volume as volume

    sentence = "原账册为原件。"
    check = "M2的原句是否在本场已成立且可随本场叙述？"
    draft, plan, report = volume.draft, chapter.proposal, chapter.report

    def start(*args, **kwargs):
        result = draft(*args, **kwargs)
        result["真实起点"]["依据记录"].append(2)
        result["真实起点"]["依据原句"].append(sentence)
        return result

    def propose(prepared):
        result = plan(prepared)
        result["起点原句"].append(dict(材料号="M2", 原句=sentence))
        scene = result["场次与候选材料编号"][0]
        scene["候选材料号"] = [*scene["候选材料号"], "M2"]
        return result

    def reviewed(data, judgments=()):
        result = report(data, judgments)
        result["核对项"].append(
            dict(
                result["核对项"][0],
                类别="待决项",
                编号=len(judgments) + 1,
                原句=check,
                计划落点="第1场",
                判定="已解决",
                依据或待写位置="M2",
                理由=sentence + "沈禾手中原件在开篇前已核，现场可见。",
            )
        )
        return result

    monkeypatch.setattr(volume, "draft", start)
    monkeypatch.setattr(chapter, "proposal", propose)
    monkeypatch.setattr(chapter, "report", reviewed)
    monkeypatch.setattr(demo, "MESSAGE", demo.MESSAGE.replace("接起", sentence + "接起"))
    return check


@pytest.mark.parametrize("merge", [False, True])
def test_case_H07_scoped_start_case_H08_merge_preserves_review(opened, scoped_start, merge):
    from tests import test_compare_flow as compare

    flow, tape, data = compare.commission(opened, decline=not merge)
    if merge:
        from novel.planning.compare.protocol import prepare
        from novel.planning.proposals.protocol import Condition
        from tests.test_compare_protocol import amended

        first = flow.schedule()
        pair = amended(flow.pair, 成立条件=[[Condition(引用="M2", 条件="无")]])
        assert prepare(flow.inputs, flow.common, pair) == "review"
        tape.expect("A02", "main", compare.vote("取乙" if first == 0 else "取甲"), "限本场复核")
        data["场次与候选材料编号"][0]["停点"] = "数完最后一船"
        tape.expect("W01", "main", dict(条目=[compare.ALLOW]))
        tape.expect("P07", "merge", data)
    tape.expect("P02", "chapter", compare.chapter.report(data), scoped_start)
    receipt = flow.adopt()
    plan = flow.db.read(lambda c: compare.chapter_result(c, receipt.actual))
    assert plan.entrance == (2,) and not plan.questions and not tape.queue
    assert flow.adopt() == receipt


def test_case_H07_scoped_unshared_premise_keeps_ordinary_chapter(opened, scoped_start, monkeypatch):
    from tests.test_proposals_flow import build

    fork, script = build(opened)
    data = fork.plan._inputs()
    assert data.entrance.keys() == {2}
    monkeypatch.setattr(fork.plan, "_inputs", lambda: replace(data, valid_facts={1}))
    assert fork.run() is None and not script.calls
    assert fork.plan.schedule() == (1,) and fork.plan.job(1).schema.key.mode == "main"


@pytest.mark.parametrize("misuse", [False, True])
def test_case_J06_pair_case_J07_scoped_writing_case_J08_restore_winner(
    opened, scoped_start, misuse
):
    from novel.planning.trial import Trials
    from novel.prompts.compile.model import canonical
    from novel.verify.extract.materials import _pin
    from novel.writing.select import Selection
    from tests import test_trials as pair

    flow, old, data = pair.opening(opened)
    raw, other = pair.variants(data)
    if misuse:
        other["必要结果及依据"][0]["前提"] = [[dict(引用="M2", 条件="无")]]
    old.expect("P07", "trial", raw)
    trial = Trials(flow)
    if misuse:
        assert trial.review().status == "original" and not old.queue
        return
    old.expect("P02", "pair", pair.reply(data, other), scoped_start)
    outcome = trial.review()
    assert outcome.status == "ready" and old.calls[-1][1].count(scoped_start) == 2
    work, tape = demo.runner(trial, old)
    demo.expect(tape, "正文：" + demo.A)
    demo.expect(tape, demo.B)
    selector = Selection(work)
    receipt = selector.adopt()
    plan, saved = _inspect(selector, receipt, outcome.branches[1].branch)
    assert plan.entrance == (2,) and len(plan.questions) == 1
    assert sum(scoped_start == x.原句 for x in plan.review.核对项) == 1
    drafts = [text for (card, _), text, _ in tape.calls if card == "W04"]
    assert len(drafts) == 2 and all("原账册为原件。" in text for text in drafts)
    first, last = (flow.inputs.aliases[k] for k in ("M1", "M2"))
    assert [
        (slot, canonical(ref), digest)
        for slot, ref, digest in saved["calls"][0]["origins"]["blocks"]
        if slot in ("本书原段", "接缝")
    ] == [("本书原段", _pin(first), first.sha256), ("接缝", _pin(last), last.sha256)]
