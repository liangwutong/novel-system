"""J05. A frozen crossing receipt, two independent variants and whole-table references."""

from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.material import Request, Versions
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def action(name, result, actor="实体1", basis="A1", needs=None):
    item = step(name, result=(result,), deadline="第1章", routes=[[needs]] if needs else [])
    item["执行者"] = [actor]
    item["预期结果"][0].update(动作=result, 完成标准=result, 受众=["实体2"])
    item["依据"] = [basis]
    return item


def scene(names, stop="许川接过原件", link=None):
    qs = (
        [dict(类别="写法选择", 关联号=link, 问题="还要看一眼封签吗？", 影响="决定是否伸手。")]
        if link
        else []
    )
    return dict(视角="实体1", 停点=stop, 候选材料号=[*names, "M1"], 新消息=[], 执笔待决项=qs)


def baseline():
    first = action("验签", "封签已核")
    second = action("交册", "许川收到原件", basis="A2", needs="结果:验签:1")
    second["依据"].append("R1")
    return dict(
        起点原句=[dict(材料号="M1", 原句="两人在渡口。")],
        当章作用="交账",
        必要结果及依据=[first, second],
        可选行动=[dict(选择=n, 适用条件="渡船未走") for n in ("叙旧", "问船")],
        后续保留事项=[],
        场次与候选材料编号=[scene(["A1", "A2"], link="A1")],
    )


def same(name):
    return dict(模式="同位替换", 分支标记=name, 完整替换项=[])


def mapping(old, new, edges=()):
    return dict(原定位=old, 新定位=new, 逐边对应=[dict(原定位=x, 新定位=y) for x, y in edges])


def ref(user, field, *targets):
    return dict(使用者=user, 字段位置=field, 新目标=list(targets))


def build():
    first = action("检查", "看过封签")
    extra = action("比照", "封签已核", needs="r3")
    last = action("交册", "许川收到原件", basis="A2", needs="r2")
    last["依据"].append("R1")
    first_scene = scene(["a3", "a2"], stop="封签已核", link="a3")
    last_scene = scene(["a1"])
    return dict(
        模式="整表重建",
        分支标记="乙",
        必要行动=[
            dict(局部键=k, 业务项=a, 结果键=[r])
            for k, a, r in (("a3", first, "r3"), ("a2", extra, "r2"), ("a1", last, "r1"))
        ],
        可选行动=[
            dict(局部键="a5", 业务项=dict(选择="找伞", 适用条件="下雨"), 结果键=[]),
            dict(局部键="a4", 业务项=baseline()["可选行动"][1], 结果键=[]),
        ],
        场次=[dict(局部键="s2", 业务项=first_scene), dict(局部键="s1", 业务项=last_scene)],
        来源映射=[
            mapping(["A1"], ["a3", "a2"]),
            mapping(["A2"], ["a1"]),
            mapping(["A1:1"], ["r2"]),
            mapping([], ["r3"]),
            mapping(["A2:1"], ["r1"]),
            mapping(["O1"], []),
            mapping([], ["a5"]),
            mapping(["O2"], ["a4"]),
            mapping(["S1"], ["s2", "s1"]),
            mapping(["S1:1"], ["s2:1"]),
        ],
        引用表=[
            ref("a3", "结果", "r3"),
            ref("a3", "依据", "A1"),
            ref("a2", "结果", "r2"),
            ref("a2", "依据", "A1"),
            ref("a2", "前提1", "r3"),
            ref("a1", "结果", "r1"),
            ref("a1", "依据", "A2", "R1"),
            ref("a1", "前提1", "r2"),
            ref("s2", "材料", "a3", "a2", "M1"),
            ref("s2", "执行结果", "r3", "r2"),
            ref("s2:1", "关联号", "a3"),
            ref("s1", "材料", "a1", "M1"),
            ref("s1", "执行结果", "r1"),
        ],
    )


@pytest.fixture
def sample():
    from novel.planning import expand as x

    snap = Versions("甲书", "s1", 1, 0, 1, 2, 1, 1, 1)
    req = Request(snap.book_id, "planning", 11, "试写1", snap, {}, parent=10)
    base = baseline()
    common = x.Common(
        req,
        1,
        1,
        ("甲", "乙"),
        (("M1", "两人在渡口。"),),
        "许川接过原件",
        "实体1",
        (("M1", "两人在渡口。"), ("R1", "必须交出原件。")),
        ("实体1", "实体2"),
        ("A1", "A2", "O1", "O2", "S1", "+可选行动", "+必要行动", "+场次"),
    )
    return x, common, dict(base, 共同停点=common.stop, 两案可变处=[same("甲"), build()])


def test_case_J05_variable_actions_relink_each_branch_once(sample):
    x, c, raw = sample
    unchanged = deepcopy(raw)
    out = x.expand(c, raw)
    a, b = out.branches
    assert raw == unchanged and out.base.model_dump() == baseline()
    assert a.proposal == out.base and b.name == "乙"
    assert [act.行动.简称 for act in b.proposal.actions()] == ["检查", "比照", "交册"]
    assert b.proposal.actions()[2].前提[0][0].引用 == "结果:比照:1"
    assert [o.选择 for o in b.proposal.可选行动] == ["找伞", "问船"]
    assert b.proposal.场次与候选材料编号[0].执笔待决项[0].关联号 == "A1"
    assert b.proposal.场次与候选材料编号[1].候选材料号 == ["A3", "M1"]
    raw["两案可变处"].reverse()
    assert x.expand(c, raw) == out
    raw["两案可变处"][0]["可选行动"][0]["业务项"]["选择"] = "借伞"
    other = x.expand(c, raw)
    assert (
        other.base == out.base
        and other.branches[0].digest == a.digest
        and other.branches[1].digest != b.digest
    )


def test_case_J05_same_position_replaces_originals_not_intermediates(sample):
    x, c, raw = sample
    row = same("乙")
    raw["两案可变处"][1] = row
    for i, o in enumerate(raw["可选行动"], 1):
        row["完整替换项"].append(dict(原表="可选行动", 原序=i, 可选行动=dict(o, 适用条件="雨后")))
    out = x.expand(c, raw)
    row["完整替换项"].reverse()
    assert x.expand(c, raw) == out
    row["完整替换项"].append(row["完整替换项"][0])
    with pytest.raises(ValueError):
        x.expand(c, raw)
    row["完整替换项"].pop()
    row["完整替换项"][0]["原序"], row["完整替换项"][1]["原序"] = 1, 2
    with pytest.raises(ValueError):
        x.expand(c, raw)


@pytest.mark.parametrize(
    "fault",
    [
        "重复",
        "错支",
        "悬空",
        "漏重连",
        "循环",
        "场外",
        "少表",
        "错听者",
        "降级",
        "歧义",
        "原序",
        "孤项",
        "错支键",
        "越权",
        "旧问题",
        "双模式",
        "同名",
    ],
)
def test_case_J05_whole_pair_rejected(sample, fault):
    x, c, raw = sample
    b = raw["两案可变处"][1]
    actions = b["必要行动"]
    if fault == "重复":
        b["可选行动"][0]["局部键"] = "a3"
    elif fault == "错支":
        b["分支标记"] = "甲"
    elif fault == "悬空":
        b["引用表"][0]["新目标"] = ["r4"]
    elif fault == "漏重连":
        actions[2]["业务项"]["前提"][0][0]["引用"] = "r3"
        b["引用表"][7]["新目标"] = ["r3"]
    elif fault == "循环":
        actions[1]["业务项"]["前提"][0][0]["引用"] = "r1"
        b["引用表"][4]["新目标"] = ["r1"]
    elif fault == "场外":
        b["场次"][1]["业务项"]["候选材料号"].append("M3")
        b["引用表"][-2]["新目标"].append("M3")
    elif fault == "少表":
        del b["场次"]
    elif fault == "错听者":
        b["场次"][0]["业务项"]["新消息"] = [dict(来源="a3", 听者=["实体1"], 可说范围="看过封签")]
        b["引用表"].append(ref("s2", "消息1", "a3"))
    elif fault == "降级":
        actions[2]["业务项"]["预期结果"][0]["完成标准"] = "许川仅听说"
    elif fault == "歧义":
        b["来源映射"].append(mapping(["S1"], ["s1"]))
    elif fault == "原序":
        b["来源映射"][0]["原定位"] = ["A9"]
    elif fault == "孤项":
        actions[1]["结果键"] = []
    elif fault == "错支键":
        actions[2]["局部键"] = "甲.a1"
    elif fault == "越权":
        actions[0]["业务项"]["执行者"] = ["实体3"]
    elif fault == "旧问题":
        b["场次"][0]["业务项"]["执笔待决项"][0]["问题号"] = 1
    elif fault == "双模式":
        b["完整替换项"] = []
    else:
        actions[2]["业务项"]["行动"]["简称"] = "检查"
    with pytest.raises(ValueError):
        x.expand(c, raw)


def test_case_J05_frozen_base_legacy_and_blocked(sample):
    x, c, raw = sample
    pair = x.expand(c, raw)
    prior = replace(c, base=pair.base)
    branches = [same("甲"), same("乙")]
    request = dict(基案指纹=pair.base_digest, 共同停点=c.stop, 两案可变处=branches)
    assert x.expand(prior, request).branches[1].proposal == pair.base
    assert x.legacy(prior, request).branches[0].proposal == pair.base
    with pytest.raises(ValueError):
        x.legacy(prior, dict(request, 两案可变处=raw["两案可变处"]))
    with pytest.raises(ValueError):
        x.expand(prior, dict(request, 基案指纹="1" * 64))
    stop = dict(试写受阻=True, 依据=[dict(材料别号="M1", 段号=1, 引句="两人在渡口。")])
    assert isinstance(x.expand(c, stop), x.Blocked)
    with pytest.raises(ValueError):
        x.expand(c, dict(stop, 两案可变处=branches))
    with pytest.raises(ValueError):
        x.expand(c, dict(stop, 依据=[]))
