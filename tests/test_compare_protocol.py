"""H08. Real H07 candidates, isolated feasibility and comparison decisions."""

import json
from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from tests.test_proposals_flow import alternate, build
from tests.test_proposals_flow import comparison_for as comparison_for
from tests.test_proposals_flow import fixture as fixture
from tests.test_proposals_flow import opened as opened
from tests.test_proposals_flow import ready as ready
from tests.test_proposals_flow import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


@pytest.fixture
def both(opened):
    fork, script = build(opened)
    script.answers["A01"] = alternate(script)
    pair = fork.run()
    inputs, common, _ = fork._inputs()
    return inputs, common, pair


def amended(pair, **changes):
    d = pair.alternative.model_copy(deep=True)
    d.行动序列[0] = d.行动序列[0].model_copy(update=changes)
    return replace(pair, alternative=d)


def vote(api, label="取甲", *, left="共01", right="共02", n=1, stop=None):
    content = dict(
        决定=label,
        关键差别=dict(
            甲=dict(行动序号=n, 依据=[left]), 乙=dict(行动序号=1, 依据=[right]), 取舍="渡口有人证"
        ),
        要保住的地方=["保留渡口过船"],
        放弃的东西=["候选放弃内容"],
    )
    if stop:
        content["共同停点"] = stop
    index = ["取甲", "取乙", "难分", "交章内试写"].index(label)
    return api.SCHEMA[index].model_validate(content)


def test_case_H08_hidden_symmetric_sources_and_mapping(both):
    from novel.planning.compare import protocol as api

    inputs, common, pair = both
    assert api.prepare(inputs, common, pair) == "compare"
    assert "关键差别" in ReplySchema(RoundKey("A02"), api.SCHEMA).output_format
    slots = []
    sides = []
    for first in (0, 1):
        packet = api.blocks(inputs, common, pair, first)
        assert all(b.scope == "visible" and b.audience == ("A02",) for b in packet)
        text = "\n".join(b.text for b in packet)
        assert all(k not in text for k in ("私有初拟", "A01", "P07", "船主等着结账", "船行复航"))
        assert text.count("沈禾持有原账册。") == 1
        assert "艄公可能听出弦外之音" in text and "共01" in text
        slots.append([b for b in packet if b.slot != "匿名两案"])
        sides.append(json.loads(next(b.text for b in packet if b.slot == "匿名两案")))
    assert slots[0] == slots[1]
    assert sides[0]["甲"] == sides[1]["乙"] and sides[0]["乙"] == sides[1]["甲"]
    one = api.decide(pair, common, 0, vote(api, "取乙"))
    assert one.status == "alternative" and one.keep == ("保留渡口过船",) and one.stop is None
    assert api.decide(pair, common, 1, vote(api, "取甲")) == one
    assert api.decide(pair, common, 1, vote(api, "取乙")).status == "original"
    assert api.decide(pair, common, 1, vote(api, "难分")).status == "review"
    bad = amended(pair, 本书依据=["A1"])
    with pytest.raises(MaterialError):
        api.decide(bad, common, 0, vote(api))
    with pytest.raises(MaterialError):
        api.decide(pair, common, 0, vote(api, n=2))
    with pytest.raises(MaterialError):
        api.decide(pair, common, 1, vote(api, right="M1"))


def test_case_H08_result_is_not_a_method_and_effects_are_not_obligations(both):
    from novel.planning.compare import protocol as api

    data, common, pair = both
    same = replace(pair, alternative=pair.original.model_copy(deep=True))
    assert api.prepare(data, common, same) == "review"
    changed = amended(same, 行动="请艄公复述船名再核对")
    assert api.prepare(data, common, changed) == "compare"
    varied = replace(
        same,
        alternative=same.alternative.model_copy(update={"后续影响": pair.alternative.后续影响}),
    )
    assert api.prepare(data, common, varied) == "compare"
    assert not varied.original.后续影响 and not varied.alternative.行动序列[0].成立条件
    trial = vote(api, "交章内试写", stop=pair.original.停点)
    assert api.decide(pair, common, 0, trial).status == "review"
    approved = api.decide(changed, common, 1, trial)
    assert approved.status == "trial" and approved.stop == pair.original.停点
    assert (
        api.decide(changed, common, 0, vote(api, "交章内试写", stop="另起一场")).status == "review"
    )


def test_case_H08_lost_origin_disclosure_or_eligibility_is_not_a_preference(both):
    from novel.planning.compare import protocol as api
    from novel.planning.proposals.protocol import Condition

    data, common, pair = both
    result = pair.alternative.行动序列[0].直接结果[0]
    for bad in (
        amended(pair, 执行者=["实体2"]),
        amended(pair, 对象=[]),
        amended(pair, 直接结果=[]),
        amended(pair, 直接结果=[result.model_copy(update={"受众": ["拟议人物:丙"]})]),
        amended(pair, 本书依据=["A1", "M999"]),
        amended(pair, 行动="由A01给出的优选方案"),
    ):
        assert api.prepare(data, common, bad) == "review"
        with pytest.raises(MaterialError):
            api.prepare(data, common, replace(pair, original=bad.alternative))
    with pytest.raises(MaterialError):
        api.prepare(data, replace(common, fingerprint="0" * 64), pair)
    with pytest.raises(MaterialError):
        api.prepare(data, common, pair, qualify=lambda *args: False)
    extra = amended(pair, 成立条件=[[Condition(引用="M1", 条件="需另获许可")]])
    with pytest.raises(MaterialError):
        api.prepare(data, common, extra)
    assert api.prepare(data, common, extra, qualify=lambda *args: True) == "compare"
    assert api.prepare(data, common, extra, qualify=lambda i, c, d, n, r: not r) == "review"


def test_case_H08_expired_obligation_and_stale_authority_stop_even_on_decline(both):
    from novel.planning.compare import protocol as api

    data, common, pair = both
    declined = replace(pair, status="review", alternative=None)
    assert api.prepare(data, common, declined) == "review"
    with pytest.raises(MaterialError):
        api.prepare(data, common, declined, qualify=lambda *args: None)
    g = data.position.volume.graph
    g.deadlines[common.action] = data.position.chapter - 1
    with pytest.raises(MaterialError, match="past_due"):
        api.prepare(data, common, declined)
