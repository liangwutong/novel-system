"""P09 compares only symmetric projections of admitted plans. No source history."""

from hashlib import sha256
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.planning.book import Proposal


class Evidence(StrictModel):
    引句: Text = Field(description="逐字照引本案‘决定’中的一项完整原句。")
    后果: Text


class Verdict(StrictModel):
    决定: Literal["甲", "乙", "均可", "需复核"]
    甲的依据: Evidence
    乙的依据: Evidence
    取舍: Text = Field(
        description="保留和放弃之处。需复核时以甲/P02/、乙/P02/、甲/L07/或乙/L07/开头，写明具体矛盾。"
    )


def distinct(a, b):
    """Ignore labels, narration and advice. Keep path, price, disclosure and dependencies."""

    def core(p):
        actions = []
        names = {x.行动.简称: str(i) for i, x in enumerate(p.actions())}
        for x in p.actions():
            item = x.model_dump(exclude={"行动", "依据", "可改范围"})
            item["类别"] = x.可改范围.类别
            for group in item["前提"]:
                for edge in group:
                    parts = edge["引用"].split(":")
                    if parts[0] == "结果":
                        parts[1] = names[parts[1]]
                        edge["引用"] = ":".join(parts)
            actions.append(item)
        if isinstance(p, Proposal):
            path = [(v.首章, v.末章, v.经历, v.交接, len(v.关键行动)) for v in p.分卷草案]
            return actions, path, p.私有安排, p.未决项
        return actions, p.本卷问题与各方选择.各方, p.预期卷末, p.私有披露安排, p.远期条件

    return core(a) != core(b)


def _sample(seq):
    if len(seq) <= 3:
        return seq
    return (seq[0], seq[len(seq) // 2], seq[-1])


def outline(plan):
    """Keep whole sentences; select by position, never quality or producer."""
    choices = [a.行动.描述 for a in plan.actions()]
    out = {"决定": tuple(_sample(choices))}
    if isinstance(plan, Proposal):
        volumes = plan.分卷草案
        out.update(
            开场=volumes[0].起点, 经历=[v.经历 for v in _sample(volumes)], 终点=volumes[-1].交接
        )
    else:
        end = plan.预期卷末
        out.update(
            经历=[(x.主体, x.选择, x.代价) for x in _sample(plan.本卷问题与各方选择.各方)],
            卷末=_sample(end.阶段结果),
            后续=_sample(end.未完目标 + end.后续可用条件),
        )
    return out


def mapping(task):
    return sha256(str(task).encode()).digest()[0] & 1


def decide(rows, first, verdict):
    for row, citation in zip(rows, (verdict.甲的依据, verdict.乙的依据), strict=True):
        check(citation.引句 in row["决定"], "wrong_plan_quote")
    if verdict.决定 == "需复核":
        aim = verdict.取舍.split("/", 2)
        check(
            len(aim) == 3
            and aim[0] in ("甲", "乙")
            and aim[1] in ("P02", "L07")
            and aim[2].strip(),
            "missing_recheck",
        )
        return (first ^ int(aim[0] == "乙"), aim[1], aim[2])
    return 0 if verdict.决定 == "均可" else first ^ int(verdict.决定 == "乙")


def position_bias(reversals):
    """A control contains two decisions on identical plans shown in opposite order."""
    pairs = [(a, b) for a, b in reversals if a in ("甲", "乙") and b in ("甲", "乙")]
    return len(pairs) >= 2 and all(a == b == pairs[0][0] for a, b in pairs)
