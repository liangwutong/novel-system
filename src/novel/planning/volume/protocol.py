"""P03's six columns. Only the ordered near chapters contain executable actions."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.planning.actions import Action


class Start(StrictModel):
    来源: Literal["开篇", "末场", "交接"]
    收据: Text
    依据记录: list[Number]
    依据原句: list[Text] = Field(description="按记录顺序逐字回引实际依据，不填预期卷末。")


class Choice(StrictModel):
    主体: Text
    选择: Text
    代价: Text


class Question(StrictModel):
    问题: Text
    各方: list[Choice]


class Match(StrictModel):
    责任号: Number
    行动: Text = Field(description="本章有序行动中的唯一简称。")


class Chapter(StrictModel):
    章号: Number
    有序行动: list[Action]
    承接: list[Match]


class Reserve(StrictModel):
    责任号: Number
    准备结果: Text
    最迟核对章: Number


class Disclosure(StrictModel):
    命题: Text
    允许受众: list[Text]
    解除条件: Text


class Forecast(StrictModel):
    阶段结果: list[Text]
    未完目标: list[Text]
    后续可用条件: list[Text]


class Proposal(StrictModel):
    真实起点: Start
    本卷问题与各方选择: Question
    近期行动: list[Chapter]
    远期条件: list[Reserve]
    私有披露安排: list[Disclosure]
    预期卷末: Forecast

    def actions(self):
        return tuple(a for ch in self.近期行动 for a in ch.有序行动)


@dataclass(frozen=True)
class Duty:
    id: int
    kind: str
    action: int
    low: int
    high: int
    requirements: tuple[int, ...]
    dependent: tuple[int, ...] = ()


def window(first, last, cutoff):
    check(
        type(first) is int
        and type(last) is int
        and type(cutoff) is int
        and 1 <= first <= last
        and first - 1 <= cutoff < last,
        "outside_volume",
    )
    return tuple(range(cutoff + 1, min(last, cutoff + 3) + 1))


def duties(plan, index, windows):
    """Project all upper actions, including prerequisites of later volumes and explicit prep."""
    v = plan.proposal.分卷草案[index - 1]
    g = plan.graph
    labels = {a.行动.简称: i for i, a in g.actions.items()}
    demands = []
    landings = plan.proposal.要求落实表
    relevant = {labels[a.行动.简称] for a in v.关键行动}
    later = {labels[a.行动.简称] for vol in plan.proposal.分卷草案[index:] for a in vol.关键行动}
    transit = {i: ({i} if i in later else set()) for i in g.actions}
    for child in reversed(g.order):
        for route in g.routes[child]:
            for dep in route:
                ref = dep.source
                if not isinstance(ref, int) and ref.version == g.version:
                    transit[ref.action].update(transit[child])
    for i in sorted(relevant):
        name = g.actions[i].行动.简称
        linked = tuple(x.要求号 for x in landings if x.行动 == name)
        interval = windows[i]
        demands.append(
            Duty(
                len(demands) + 1,
                "承接",
                i,
                interval.low,
                interval.high,
                linked,
                tuple(sorted(transit[i])),
            )
        )
    for x in landings:
        if x.行动 == "无":
            continue
        for p in sorted(set(x.准备章位)):
            if v.首章 <= p <= v.末章:
                check(p < x.起章, "late_preparation")
                demands.append(Duty(len(demands) + 1, "准备", labels[x.行动], p, p, (x.要求号,)))
    return tuple(demands)


def bindings(proposal, required, expected):
    position = {}
    check(tuple(x.章号 for x in proposal.近期行动) == expected, "wrong_window")
    for chapter in proposal.近期行动:
        names = {a.行动.简称 for a in chapter.有序行动}
        check(names and len(names) == len(chapter.有序行动), "empty_chapter")
        for link in chapter.承接:
            n = link.责任号
            check(n in required and n not in position and link.行动 in names, "unbound_duty")
            d = required[n]
            check(d.low <= chapter.章号 <= d.high, "missed_deadline")
            position[n] = (chapter.章号, link.行动)
    for r in proposal.远期条件:
        n = r.责任号
        check(n in required and n not in position, "duplicate_duty")
        d = required[n]
        check(max(expected[-1] + 1, d.low) <= r.最迟核对章 <= d.high, "invalid_reservation")
        position[n] = (r.最迟核对章, None)
    check(position.keys() == required.keys(), "missing_duty")
    return position


def local_conditions(turn):
    """Only a single local route, blocked solely by qualifiers on earlier results."""
    if not (
        turn.scope["mode"] == "main"
        and turn.scope.get("volume_index")
        and turn.decision["next"] == "pending"
    ):
        return []
    trial = turn.decision["trial"]
    earlier, rows = {}, []
    for n, a in enumerate(turn.value.actions(), 1):
        if len(a.前提) > 1:
            return []
        for group in a.前提:
            for dep in group:
                if dep.条件 == "无":
                    continue
                if dep.引用 not in earlier:
                    return []
                rows.append(
                    dict(行动编号=n, 引用=dep.引用, 前项标准=earlier[dep.引用], 原条件=dep.条件)
                )
        for j, out in enumerate(a.预期结果, 1):
            earlier[f"结果:{a.行动.简称}:{j}"] = out.完成标准
    if trial["待查"] or set(trial["联合"]) != {f"卷内使用条件{r['行动编号']}" for r in rows}:
        return []
    return rows


def restatement(turn, proposal, review=None):
    rows = local_conditions(turn)
    check(rows, "revision_scope")
    before = turn.value.model_dump()
    for ch in before["近期行动"]:
        for action in ch["有序行动"]:
            for group in action["前提"]:
                for dep in group:
                    dep["条件"] = "无"
    # Keeping the original is a valid refusal. The trial then stays pending.
    check(
        proposal.model_dump() == before or (review is None and proposal == turn.value),
        "revision_scope",
    )
    if review is not None:
        evidence = {x.编号: x.必要前提 for x in review.核对项 if x.类别 == "行动"}
        check(
            all(r["原条件"] in evidence.get(r["行动编号"], ()) for r in rows),
            "unreviewed_condition",
        )


def revise(previous, report, new, requirements):
    """P02 may send individual actions back, never change the already approved starting point."""
    scope = report.处理范围
    allowed = set(scope.受影响行动)
    linked = {r.行动 for r in requirements if r.要求号 in scope.受影响要求}
    before = previous.model_dump()
    after = new.model_dump()
    i = 0
    for data in before["近期行动"]:
        for j, action in enumerate(data["有序行动"]):
            if i + 1 in allowed or action["行动"]["简称"] in linked:
                check(i < len(new.actions()), "revision_scope")
                data["有序行动"][j] = new.actions()[i].model_dump()
            i += 1
    check(before == after and previous != new, "revision_scope")
