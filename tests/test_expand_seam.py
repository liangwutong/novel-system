"""Z1 is a seam, not a factual premise shared by the branches."""

from dataclasses import replace

import pytest

from tests.test_expand import same
from tests.test_expand import sample as sample

pytestmark = pytest.mark.offline


def test_case_J05_locked_tail_can_start_both_branches_but_grants_no_fact(sample):
    x, common, data = sample
    phrase = "岸上有人叫他。"
    seam = ("Z1", phrase)
    req = replace(common.request, expected=replace(common.request.expected, last_chapter=1))
    c = replace(common, request=req, chapter=2, material=common.material + (seam,), start=(seam,))
    with pytest.raises(ValueError):
        replace(c, start=common.start)
    with pytest.raises(ValueError):
        replace(c, start=(("Z1", "改写的句子"),))
    data["起点原句"] = [dict(材料号="Z1", 原句=phrase)]
    data["两案可变处"] = [same("甲"), same("乙")]
    for a in data["必要结果及依据"]:
        a["最迟核对处"] = "第2章"
    s = data["场次与候选材料编号"][0]
    s["候选材料号"].append("Z1")
    assert all(v.proposal.起点原句[0].原句 == phrase for v in x.expand(c, data).branches)
    raw = dict(试写受阻=True, 依据=[dict(材料别号="Z1", 段号=1, 引句=phrase)])
    assert isinstance(x.expand(c, raw), x.Blocked)
    s["新消息"] = [dict(来源="Z1", 听者=["实体1"], 可说范围=phrase)]
    with pytest.raises(ValueError):
        x.expand(c, data)
    s["新消息"] = []
    s["执笔待决项"][0].update(类别="范围争议", 关联号="Z1")
    with pytest.raises(ValueError):
        x.expand(c, data)
    s["执笔待决项"] = []
    data["必要结果及依据"][0]["依据"].append("Z1")
    with pytest.raises(ValueError):
        x.expand(c, data)
