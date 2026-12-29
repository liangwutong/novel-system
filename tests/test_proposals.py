"""H07. A genuine choice must exist before either round is sent."""

from copy import deepcopy

import pytest

from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import source as source
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def test_case_H07_choice_is_one_independent_fork_or_join(archive):
    from novel.planning.proposals import select

    actions, svc, receipt = archive

    def choose(rows, ids):
        graph = svc.db.read(lambda c: actions.build(c, receipt.actual, 1, rows))
        return select(graph, ids)

    rows = [step(), step("归档", routes=[["结果:查账:1"]]), step("移交", routes=[["结果:查账:2"]])]
    assert choose(rows, [1]) == 1
    rows[2]["前提"][0].append(dict(引用="结果:归档:1", 条件="无"))
    assert choose(rows, [1]) is None
    rows[2]["执行者"] = ["实体2"]
    rows.append(step("对质", routes=[["结果:归档:1", "结果:移交:1"]]))
    assert choose(rows, [4]) is None
    rows[2]["前提"] = []
    assert choose(rows, [4]) == 4
    rows[0]["可改范围"]["类别"] = "改道"
    rows[1]["可改范围"]["类别"] = "关系"
    assert choose(rows, [2, 1, 4]) == 1
    rows[0]["可改范围"]["办法"] = False
    assert choose(rows, [1, 2, 4]) == 2
    rows[1]["可改范围"]["可变处"] = "无"
    assert choose(rows, [1, 2]) is None
    rows[1]["可改范围"]["可变处"] = "递交办法"
    rows[2]["可改范围"]["类别"] = "重现"
    assert choose(rows, [3, 2]) == 2


def raw():
    item = step()
    item.update(依据=["A1", "M1"])
    return dict(
        起点原句=[dict(材料号="M1", 原句="沈禾守在码头。")],
        当章作用="收存两册",
        必要结果及依据=[item],
        可选行动=[
            dict(
                行动="递旧账时故意遮住落款",
                执行者=["实体1"],
                对象=[],
                成立条件=[[dict(引用="结果:1:1", 条件="无人看见")]],
                直接结果=[],
                本书依据=["M1"],
            )
        ],
        后续保留事项=[],
        场次与候选材料编号=[
            dict(视角="实体1", 停点="合上账册", 候选材料号=["A1", "M1"], 新消息=[], 执笔待决项=[])
        ],
        比较项=dict(
            场序=1,
            行动序列=[dict(来源="必要结果及依据", 序号=1), dict(来源="可选行动", 序号=1)],
            后续影响=[dict(行动序号=2, 影响="同伴可能生疑", 条件=["察觉遮掩"], 依据=["M1"])],
            不确定事项=[],
        ),
    )


def test_case_H07_six_columns_and_effects_stay_local():
    from novel.gateway.schema import ReplySchema
    from novel.planning.proposals import protocol as p
    from novel.prompts import RoundKey

    assert "比较项" in ReplySchema(RoundKey("P07", "compare"), p.Initial).output_format
    assert "按原意写" in ReplySchema(RoundKey("A01"), (p.Decline, p.Another)).output_format
    item = p.Initial.model_validate(raw())
    direct = p.expand(item)
    assert len(direct.行动序列) == 2 and direct.停点 == "合上账册"
    other = p.Another(决定="另提一案", 比较项=direct)
    assert p.expand(other) == direct
    p.verify(direct, {"M1", "A1"}, "A1")
    plan = p.core(item)
    assert "同伴可能生疑" not in plan.model_dump_json()
    assert plan.可选行动[0].选择 == "递旧账时故意遮住落款"
    for bad in ("结果:2:1", "结果:1:3", "结果:3:1", "M2"):
        alt = deepcopy(direct)
        route = alt.行动序列[1].成立条件[0]
        route[0] = route[0].model_copy(update={"引用": bad})
        with pytest.raises(ValueError):
            p.verify(alt, {"M1", "A1"}, "A1")
    bad = raw()
    bad["比较项"]["场序"] = 2
    with pytest.raises(ValueError):
        p.expand(p.Initial.model_validate(bad))
    bad = raw()
    bad["比较项"]["行动序列"].reverse()
    with pytest.raises(ValueError):
        p.verify(p.expand(p.Initial.model_validate(bad)), {"M1", "A1"}, "A1")


@pytest.mark.parametrize("source", ["R1", "A1", "Z1", "H1"])
def test_case_H07_shared_alias_is_not_necessarily_a_fact(source):
    from novel.planning.proposals import protocol as p

    initial = p.Initial.model_validate(raw())
    direct = p.expand(initial)
    cond = direct.行动序列[1].成立条件[0]
    cond[0] = cond[0].model_copy(update={"引用": source})
    with pytest.raises(ValueError, match="unknown_premise"):
        p.verify(direct, {"A1", "R1", "Z1", "M1", "H1"}, "A1", facts={"M1"})
    cond[0] = cond[0].model_copy(update={"引用": "M1"})
    p.verify(direct, {"A1", "M1"}, "A1", facts={"M1"})
