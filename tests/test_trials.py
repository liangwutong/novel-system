"""J06. Exercise the two real P07 sources through a single versioned P02 pair."""

from copy import deepcopy

import pytest

from novel.core.material import MaterialError
from novel.core.rights.policy import fingerprint
from novel.workflow import graph
from tests import test_planning_chapter as chapter
from tests.integration.learning.replay import Script
from tests.test_compare_flow import commission, vote
from tests.test_compare_flow import comparison_for as comparison_for
from tests.test_compare_flow import fixture as fixture
from tests.test_compare_flow import opened as opened
from tests.test_compare_flow import ready as ready
from tests.test_compare_flow import source as source
from tests.test_expand import same
from tests.test_proposals_flow import build

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


def opening(opened):
    from novel.planning.compare import Compare

    fork, old = build(opened, kind="普通")
    data = old.answers["P07"]
    del data["比较项"]
    data["场次与候选材料编号"][0]["执笔待决项"] = [chapter.question()]
    tape = Script(old.cfg, old.service)
    p = fork.plan
    p.gateway = tape.gateway()
    tape.expect("P07", "main", data)
    (step,) = p.schedule()
    p.execute(step)
    return Compare(fork), tape, data


def variants(data):
    left = deepcopy(data)
    changed = deepcopy(left["必要结果及依据"][0])
    changed["行动"]["描述"] = "指着渡船的缆绳，向艄公核对船号"
    other = same("乙")
    other["完整替换项"].append(dict(原表="必要行动", 原序=1, 必要行动=changed))
    right = deepcopy(left)
    right["必要结果及依据"] = [changed]
    return dict(
        基案指纹=fingerprint(data), 共同停点="目送渡船", 两案可变处=[other, same("甲")]
    ), right


def reply(data, other):
    def one(name, draft):
        questions = draft["场次与候选材料编号"][0]["执笔待决项"]
        verdict = chapter.report(draft, ["可选"] * len(questions))
        return dict(分支别号=name, 核验结果=verdict)

    return dict(条目=[one("乙", other), one("甲", data)])


def test_case_J06_opening_pair_approval_is_reversible_and_separate(opened):
    from novel.planning.trial import Trials

    flow, tape, data = opening(opened)
    raw, other = variants(data)
    tape.expect("P07", "trial", raw, "共同停点")
    trial = Trials(flow)
    pair = trial.expand()
    assert pair.base_digest == raw["基案指纹"]
    with pytest.raises(ValueError):
        flow.plan.schedule()
    tape.expect("P02", "pair", reply(data, other), "分支别号", "向艄公核对船号")
    result = Trials(flow).review()
    assert result.status == "ready" and not result.frozen
    a, b = result.branches
    assert (a.alias, b.alias) == ("甲", "乙")
    assert a.graph.version != b.graph.version and a.branch != b.branch
    assert a.questions[0].id != b.questions[0].id
    assert a.questions[0].state == b.questions[0].state == "可选"
    assert a.review.核对项[0].原句 == data["必要结果及依据"][0]["行动"]["描述"]
    assert b.review.核对项[0].原句 == other["必要结果及依据"][0]["行动"]["描述"]
    assert all(x.approval for x in (a, b))
    assert Trials(flow).review().branches[0].approval == a.approval
    assert not tape.queue and len(tape.calls) == 3
    assert not flow.plan._adoption()
    assert flow.db.read(lambda c: graph.head(c, flow.b)) == flow.snap
    assert (
        flow.db.read(lambda c: c.execute("SELECT count(*) FROM trial_branches").fetchone()[0]) == 2
    )
    assert (
        flow.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM tasks WHERE acceptance IN ('P08','W04')"
            ).fetchone()[0]
        )
        == 0
    )


def test_case_J06_frozen_a02_round_does_not_read_or_reuse_both(opened):
    from novel.planning.trial import Trials

    flow, tape, data = commission(opened, trial=True)
    raw, other = variants(data)
    tape.expect("A02", "main", vote("交章内试写", stop="目送渡船"))
    tape.expect("P07", "trial", raw, "缆绳")
    tape.expect("P02", "pair", reply(data, other))
    result = Trials(flow).review()
    assert result.status == "ready" and result.frozen and result.stop == "目送渡船"
    assert not tape.queue and [k[0] for k, _, _ in tape.calls] == ["A02", "P07", "P02"]
    with pytest.raises(MaterialError, match="trial_required"):
        flow.adopt()


@pytest.mark.parametrize(
    "fault", ["stop", "foreign", "dropped", "disclosure", "wrong_question", "repeated"]
)
def test_case_J06_unfair_or_unbound_never_dispatches_either_side(opened, fault):
    from novel.planning.trial import Trials

    flow, tape, data = opening(opened)
    raw, other = variants(data)
    invalid = reply(data, other)
    if fault == "stop":
        raw["共同停点"] = "换到明日"
    elif fault == "foreign":
        other["必要结果及依据"][0]["依据"].append("M999")
    elif fault == "dropped":
        other["必要结果及依据"][0]["依据"].remove("M1")
    elif fault == "disclosure":
        scene = deepcopy(data["场次与候选材料编号"][0])
        scene["新消息"] = [dict(来源="M1", 场合="码头", 听者=["读者"], 可说范围="沈禾持有原账册。")]
        raw["两案可变处"][0]["完整替换项"].append(dict(原表="场次", 原序=1, 场次=scene))
    elif fault == "wrong_question":
        invalid["条目"][0]["核验结果"]["核对项"][-1]["原句"] = "另一支的问题"
    else:
        invalid["条目"][0]["分支别号"] = "甲"
    tape.expect("P07", "trial", raw)
    if fault in ("wrong_question", "repeated"):
        tape.expect("P02", "pair", invalid)
    result = Trials(flow).review()
    assert result.status == "original" and not result.branches and not tape.queue
    assert not flow.plan._adoption()
    tape.expect("P02", "chapter", chapter.report(data, ["可选"]))
    receipt = Trials(flow).fallback()
    saved = flow.db.read(lambda c: chapter_result(c, receipt.actual))
    assert saved.proposal.model_dump() == data and saved.branch == "main"
    assert not tape.queue


def chapter_result(c, snapshot):
    from novel.planning.chapter import results

    return results(c, snapshot)


def split(data):
    from tests.test_expand import mapping, ref
    from tests.test_planning_chapter import question

    first = deepcopy(data["必要结果及依据"][0])
    first["行动"] = dict(简称="看船", 描述="沈禾靠上码头，循着缆绳找船")
    first["预期结果"][0].update(动作="察看", 完成标准="看见渡船")
    last = deepcopy(data["必要结果及依据"][0])
    last["前提"] = [[dict(引用="r1", 条件="无")]]
    enter = deepcopy(data["场次与候选材料编号"][0])
    enter.update(
        停点="看清船影",
        候选材料号=["a1", "M1"],
        执笔待决项=[dict(question("先看缆绳还是先问船号？"), 关联号="a1")],
    )
    leave = dict(enter, 停点="目送渡船", 候选材料号=["a2", "M1"], 执笔待决项=[])
    delta = dict(
        模式="整表重建",
        分支标记="乙",
        必要行动=[
            dict(局部键=k, 业务项=a, 结果键=[r])
            for k, a, r in (("a1", first, "r1"), ("a2", last, "r2"))
        ],
        可选行动=[],
        场次=[dict(局部键="s1", 业务项=enter), dict(局部键="s2", 业务项=leave)],
        来源映射=[
            mapping(["A1"], ["a1", "a2"]),
            mapping(["A1:1"], ["r2"]),
            mapping([], ["r1"]),
            mapping(["S1"], ["s1", "s2"]),
            mapping(["S1:1"], ["s1:1"]),
        ],
        引用表=[
            ref("a1", "结果", "r1"),
            ref("a1", "依据", "A1", "M1"),
            ref("a2", "结果", "r2"),
            ref("a2", "依据", "A1", "M1"),
            ref("a2", "前提1", "r1"),
            ref("s1", "材料", "a1", "M1"),
            ref("s1", "执行结果", "r1"),
            ref("s1:1", "关联号", "a1"),
            ref("s2", "材料", "a2", "M1"),
            ref("s2", "执行结果", "r2"),
        ],
    )
    return dict(基案指纹=fingerprint(data), 共同停点="目送渡船", 两案可变处=[same("甲"), delta])


def test_case_J06_unequal_scenes_reconnect_results_and_recheck_resources(opened):
    from novel.planning import joint, resources
    from novel.planning.trial import Trials

    flow, tape, data = opening(opened)
    trial = Trials(flow)
    raw = split(data)
    tape.expect("P07", "trial", raw)
    pair = trial.expand()
    draft = pair.branches[1].proposal.model_dump()
    answer = reply(data, draft)
    second = draft["必要结果及依据"][1]["行动"]
    items = answer["条目"][0]["核验结果"]["核对项"]
    items.insert(1, dict(items[0], 编号=2, 原句=second["描述"], 计划落点=second["简称"]))
    seen = set()

    def terms(stage, upper, problem, local):
        assert upper.digest == problem.digest and stage == "D12"
        seen.add(local.alias)
        pools = (resources.Pool("账册"),)
        uses = (resources.Use(1, ("账册",), "渡口"),)
        return joint.Terms(resources=resources.Resources(stage, "封签", pools, uses))

    flow.plan.terms = terms
    tape.expect(
        "P02", "pair", answer, "先看缆绳还是先问船号", "分卷结果与本支落点", '"A1:1":"A2:1"'
    )
    result = trial.review()
    assert result.status == "ready" and seen == {"甲", "乙"}
    a, b = result.branches
    assert (len(a.proposal.场次与候选材料编号), len(b.proposal.场次与候选材料编号)) == (1, 2)
    assert all(not k.startswith("上案:") for k in b.graph.actions[1].依据)
    assert any(k.startswith("上案:") for k in b.graph.actions[2].依据)
    assert b.graph.routes[2][0][0].source.action == 1
    flow.plan.terms = None
    with pytest.raises(MaterialError):
        Trials(flow).review()
    assert not tape.queue and not flow.plan._adoption()


def test_case_J06_received_before_restart_then_revoked_is_not_a_new_trial(opened):
    from novel.core.runtime import Phase
    from novel.planning.trial import Trials

    flow, tape, data = opening(opened)
    raw, other = variants(data)
    tape.expect("P07", "trial", raw)
    trial = Trials(flow)
    trial.expand()
    tape.expect("P02", "pair", reply(data, other))
    clock = tape.runtime.clock

    def stop(event):
        if event.phase == Phase.AFTER_RECEIVE:
            raise InterruptedError("after receiving the pair")

    clock.pause = stop
    with pytest.raises(InterruptedError):
        trial.review()
    clock.pause = lambda _: None
    clock.seconds += 601
    assert Trials(flow).review().status == "ready"
    assert not tape.queue and len(tape.calls) == 3
    flow.db.write(
        lambda c: (
            c.execute("""INSERT INTO revoked_sources
        SELECT book_id,json_extract(evidence,'$.sources[0].stamp')
        FROM trial_branches WHERE alias='乙'""").rowcount
        )
    )
    with pytest.raises(MaterialError, match="trial_source_revoked"):
        Trials(flow).review()
    assert len(tape.calls) == 3 and not flow.plan._adoption()


def test_case_J06_cannot_auto_promote_when_original_fails_recheck(opened):
    from novel.planning.trial import Trials

    flow, tape, data = commission(opened, trial=True)
    tape.expect("A02", "main", vote("交章内试写", stop="目送渡船"))
    tape.expect(
        "P07",
        "trial",
        dict(试写受阻=True, 依据=[dict(材料别号="M1", 段号=1, 引句=data["起点原句"][0]["原句"])]),
    )
    rejection = chapter.report(data)
    rejection["结论"] = "定点改计划"
    rejection["处理范围"].update(受影响行动=[1], 最小改处="退回P07复核执行者")
    rejection["核对项"][-1].update(判定="缺口")
    tape.expect("P02", "chapter", rejection)
    with pytest.raises(MaterialError, match="original_unapproved"):
        Trials(flow).fallback()
    assert Trials(flow).review().status == "blocked"
    assert not tape.queue and not flow.plan._adoption()


def test_case_J06_protected_budget_reopens_only_first_proposal(opened, monkeypatch):
    from novel.planning import trial

    flow, tape, data = opening(opened)
    monkeypatch.setattr(trial, "eligible", lambda gateway, key, profile: False)
    worker = trial.Trials(flow)
    assert worker.review().status == "original"
    tape.expect("P02", "chapter", chapter.report(data, ["可选"]))
    assert trial.Trials(flow).fallback().successors
    assert [k for k, _, _ in tape.calls] == [("P07", "main"), ("P02", "chapter")]


def unspecified_opening(opened, monkeypatch):
    draft = chapter.volume.draft

    def unspecified(*args, **kwargs):
        data = draft(*args, **kwargs)
        data["近期行动"][0]["有序行动"][0]["预期结果"][0]["场合"] = "不限"
        return data

    monkeypatch.setattr(chapter.volume, "draft", unspecified)
    return opening(opened)


def test_case_J06_occasion_refines_unspecified_plan_through_restore(opened, monkeypatch):
    from novel.planning.trial import Trials

    flow, tape, data = unspecified_opening(opened, monkeypatch)
    raw, other = variants(data)
    other["必要结果及依据"][0]["预期结果"][0]["场合"] = "码头问讯处"
    tape.expect("P07", "trial", raw)
    tape.expect("P02", "pair", reply(data, other), "码头问讯处", "须亲手")
    permits = Trials(flow).review().branches
    assert [p.graph.actions[1].预期结果[0].场合 for p in permits] == ["不限", "码头问讯处"]
    restored = Trials(flow).review().branches
    assert [p.approval for p in restored] == [p.approval for p in permits]
    assert len(tape.calls) == 3 and not tape.queue


def test_case_J06_occasion_revalidates_pending_original_before_expansion(opened):
    from novel.planning.trial import Trials
    from novel.prompts.compile.model import canonical

    flow, tape, data = opening(opened)
    # Simulate an unadopted chapter accepted before occasion inheritance was checked.
    data["必要结果及依据"][0]["预期结果"][0]["场合"] = "不限"

    flow.db.write(
        lambda c: (
            c.execute(
                "UPDATE chapter_plan_outputs SET response=? WHERE step=1", (canonical(data),)
            ).rowcount
        )
    )
    with pytest.raises(MaterialError, match="changed_occasion"):
        Trials(flow).expand()
    assert len(tape.calls) == 1


def test_case_J06_occasion_rechecks_expansion_from_accepted_answer(opened):
    from novel.planning.trial import Trials
    from novel.prompts.compile.model import canonical

    flow, tape, data = opening(opened)
    raw, _ = variants(data)
    tape.expect("P07", "trial", raw)
    pair = Trials(flow).expand()
    cached = pair.model_dump()
    cached["branches"][1]["proposal"]["必要结果及依据"][0]["可改范围"]["保留边界"] = "无"
    content = canonical(cached)

    def stale_expansion(c):
        row = c.execute("SELECT scope,packet,result_ref FROM trial_expansions").fetchone()
        digest = fingerprint([*row, content])
        c.execute("UPDATE trial_expansions SET outcome=?,digest=?", (content, digest))

    flow.db.write(stale_expansion)
    with pytest.raises(MaterialError, match="changed_trial"):
        Trials(flow).expand()
    assert len(tape.calls) == 2


def test_case_J06_occasion_ambiguous_delivery_reopens_only_original(opened, monkeypatch):
    from novel.planning.trial import Trials
    from tests.test_expand import mapping

    flow, tape, data = unspecified_opening(opened, monkeypatch)
    raw = split(data)
    branch = raw["两案可变处"][1]
    first, last = branch["必要行动"]
    first["业务项"]["预期结果"] = deepcopy(last["业务项"]["预期结果"])
    first["业务项"]["预期结果"][0]["场合"] = "码头问讯处"
    last["业务项"]["预期结果"][0]["场合"] = "检票口"
    branch["来源映射"][1:3] = [mapping(["A1:1"], ["r1", "r2"])]
    tape.expect("P07", "trial", raw)
    trial = Trials(flow)
    result = trial.review()
    assert result.status == "original" and result.reason == "unclear_responsibility"
    assert not result.branches and not flow.db.read(trial._branches)
    assert Trials(flow).review().status == "original"
    tape.expect("P02", "chapter", chapter.report(data, ["可选"]))
    assert Trials(flow).fallback().successors and not tape.queue
