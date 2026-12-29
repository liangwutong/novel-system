from copy import deepcopy
from dataclasses import replace

import pytest

from tests.test_expand import mapping, ref, scene
from tests.test_expand import sample as sample

pytestmark = pytest.mark.offline


def test_case_J05_merge_independent_actions_and_scenes_retains_questions(sample):
    x, c, raw = sample
    first, second = raw["必要结果及依据"]
    second["前提"] = []
    raw["场次与候选材料编号"] = [scene(["A1"], stop="封签已核", link="A1"), scene(["A2"])]
    combined = deepcopy(first)
    combined["依据"].extend(second["依据"])
    combined["预期结果"].extend(second["预期结果"])
    raw["两案可变处"][1] = dict(
        模式="整表重建",
        分支标记="乙",
        必要行动=[dict(局部键="a1", 业务项=combined, 结果键=["r2", "r1"])],
        可选行动=[],
        场次=[dict(局部键="s1", 业务项=scene(["a1"], link="a1"))],
        来源映射=[
            mapping(["A1", "A2"], ["a1"]),
            mapping(["A1:1"], ["r2"]),
            mapping(["A2:1"], ["r1"]),
            mapping(["O1"], []),
            mapping(["O2"], []),
            mapping(["S1", "S2"], ["s1"]),
            mapping(["S1:1"], ["s1:1"]),
        ],
        引用表=[
            ref("a1", "依据", "A1", "A2", "R1"),
            ref("a1", "结果", "r2", "r1"),
            ref("s1", "材料", "a1", "M1"),
            ref("s1", "执行结果", "r2", "r1"),
            ref("s1:1", "关联号", "a1"),
            ref("L1", "关联号", "r1"),
        ],
    )
    c = replace(c, editable=(*c.editable, "S2"), external=(("L1", "A2:1"),))
    a, b = x.expand(c, raw).branches
    assert len(a.proposal.actions()) == len(a.proposal.场次与候选材料编号) == 2
    assert (
        len(b.proposal.actions()) == len(b.proposal.场次与候选材料编号) == 1
        and b.keys["r1"] == "A1:2"
    )
    assert b.references[-1].新目标 == ["r1"]
    raw["两案可变处"][1]["引用表"][-1]["新目标"] = ["r2"]
    with pytest.raises(ValueError, match="ambiguous_external"):
        x.expand(c, raw)


def test_case_J05_equal_size_reorder_and_many_to_many_connections(sample):
    x, c, raw = sample
    b = raw["两案可变处"][1]
    before = x.expand(c, raw)
    b["可选行动"][0]["业务项"] = raw["可选行动"][0]
    b["可选行动"].reverse()
    b["来源映射"][5:8] = [mapping(["O2"], ["a4"]), mapping(["O1"], ["a5"])]
    after = x.expand(c, raw)
    assert after.base_digest == before.base_digest and after.branches[0] == before.branches[0]
    assert after.branches[1].proposal.可选行动 == after.base.可选行动[::-1]
    b["来源映射"][5:7] = [
        mapping(["O1", "O2"], ["a4", "a5"], [("O1", "a4"), ("O1", "a5"), ("O2", "a5")])
    ]
    assert x.expand(c, raw).branches[1].proposal == after.branches[1].proposal
    del b["来源映射"][5]["逐边对应"][1]
    with pytest.raises(ValueError, match="disconnected_mapping"):
        x.expand(c, raw)


def test_case_J05_missing_condition_cannot_be_hidden_in_an_alternative(sample):
    x, c, raw = sample
    b = raw["两案可变处"][1]
    # Even a valid material does not replace a mandatory prior result.
    b["必要行动"][2]["业务项"]["前提"].append([dict(引用="M1", 条件="无")])
    b["引用表"].append(ref("a1", "前提2", "M1"))
    with pytest.raises(ValueError, match="A2.*a1"):
        x.expand(c, raw)
    raw["必要结果及依据"][1]["前提"].append([dict(引用="M1", 条件="无")])
    assert x.expand(c, raw).branches[1].proposal.actions()[-1].前提[1][0].引用 == "M1"
    b["必要行动"][2]["业务项"]["前提"][1][0]["条件"] = "随便"
    with pytest.raises(ValueError, match="A2.*a1"):
        x.expand(c, raw)


def test_case_J05_fixed_following_action_can_relink_only_after_approved_change(sample):
    x, c, raw = sample
    b = raw["两案可变处"][1]
    b["可选行动"][0]["业务项"] = raw["可选行动"][0]
    b["来源映射"][5:7] = [mapping(["O1"], ["a5"])]
    assert x.expand(replace(c, editable=("A1", "A2", "S1")), raw)
    with pytest.raises(ValueError, match="fixed_position"):
        x.expand(replace(c, editable=("A1", "S1")), raw)
    c = replace(c, external=(("H1", "A1"),))
    with pytest.raises(ValueError, match="ambiguous_external"):
        x.expand(c, raw)
    b["引用表"].append(ref("H1", "关联号", "a2"))
    assert x.expand(c, raw).branches[1].references[-1].新目标 == ["a2"]


def test_case_J05_outside_message_or_late_deadline_cannot_be_inherited(sample):
    x, c, raw = sample
    b = raw["两案可变处"][1]
    b["场次"][0]["业务项"]["新消息"] = [dict(来源="M1", 听者=["实体2"], 可说范围="两人在渡口。")]
    b["引用表"].append(ref("s2", "消息1", "M1"))
    with pytest.raises(ValueError, match="message_scope"):
        x.expand(c, raw)
    raw["场次与候选材料编号"][0]["新消息"] = deepcopy(b["场次"][0]["业务项"]["新消息"])
    assert x.expand(c, raw)
    b["必要行动"][2]["业务项"]["最迟核对处"] = "第2章"
    with pytest.raises(ValueError, match="lost_deadline"):
        x.expand(c, raw)


def test_case_J05_legacy_mode_is_read_only_and_equal_positions_only(sample):
    x, c, raw = sample
    raw["两案可变处"] = [dict(分支标记=k, 完整替换项=[]) for k in ("甲", "乙")]
    history = x.legacy(c, raw)
    assert history.revision == 1
    with pytest.raises(ValueError):
        x.expand(c, raw)
    raw["两案可变处"][0]["完整替换项"] = [
        dict(原表="必要行动", 原序=2, 必要行动=raw["必要结果及依据"][0])
    ]
    with pytest.raises(ValueError):
        x.legacy(c, raw)


def test_case_J05_inherited_result_object_stays_bound(sample):
    x, common, reply = sample
    action = reply["必要结果及依据"][0]
    action["预期结果"][0]["对象"] = []
    branch = reply["两案可变处"][1]["必要行动"][1]["业务项"]
    assert branch["预期结果"][0]["对象"] == action["对象"]
    x.expand(common, reply)
    assert not action["预期结果"][0]["对象"]
    branch["预期结果"][0]["对象"] = ["拟议物件:另一册"]
    with pytest.raises(ValueError, match="lost_result"):
        x.expand(common, reply)


@pytest.mark.parametrize("whole", [False, True])
def test_case_J05_result_occasion_and_scope_survive_both_trial_modes(sample, whole):
    from tests.test_expand import same

    x, common, reply = sample
    source = reply["必要结果及依据"][0]
    source["预期结果"][0]["场合"] = "不限"
    if whole:
        # The second action, not its preceding setup, owns the original result.
        branch = reply["两案可变处"][1]["必要行动"][1]["业务项"]
    else:
        branch = deepcopy(source)
        delta = same("乙")
        delta["完整替换项"].append(dict(原表="必要行动", 原序=1, 必要行动=branch))
        reply["两案可变处"][1] = delta
    branch["行动"]["描述"] = "借斜光亲手验封签"
    branch["预期结果"][0]["场合"] = "公堂"
    pair = x.expand(common, reply)
    assert pair.branches[0].proposal.actions()[0].预期结果[0].场合 == "不限"
    assert pair.branches[1].proposal.actions()[int(whole)].预期结果[0].场合 == "公堂"
    if not whole:
        fixed = replace(common, editable=tuple(k for k in common.editable if k != "A1"))
        with pytest.raises(ValueError, match="fixed_position"):
            x.expand(fixed, reply)
        with pytest.raises(ValueError, match="needs_rebuild"):
            x.legacy(common, reply)
    source["预期结果"][0]["场合"] = "公堂"
    for place in ("密室", "不限"):
        branch["预期结果"][0]["场合"] = place
        with pytest.raises(ValueError):
            x.expand(common, reply)
    branch["预期结果"][0]["场合"] = "公堂"
    assert x.expand(common, reply)
    for field, value in (("保留边界", "无"), ("可变处", "整个事件"), ("执行者", True)):
        old = branch["可改范围"][field]
        branch["可改范围"][field] = value
        with pytest.raises(ValueError):
            x.expand(common, reply)
        branch["可改范围"][field] = old
