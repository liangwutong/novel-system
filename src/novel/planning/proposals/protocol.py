"""The filing projection excludes comparison-only facts, effects and uncertainty."""

import re
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.planning.actions.protocol import Premise, Result
from novel.planning.chapter.protocol import Option, Proposal
from novel.prompts.compile.model import canonical


class Condition(Premise):
    引用: Text = Field(description="本轮共同材料别号或结果:行动序号:结果序号，均从1起。")


class Step(StrictModel):
    行动: Text
    执行者: list[Text]
    对象: list[Text]
    成立条件: list[list[Condition]]
    直接结果: list[Result]
    本书依据: list[Text]


class Effect(StrictModel):
    行动序号: Number
    影响: Text
    条件: list[Text]
    依据: list[Text]


class Reference(StrictModel):
    来源: Literal["必要结果及依据", "可选行动"]
    序号: Number


class Pointer(StrictModel):
    场序: Number
    行动序列: list[Reference]
    后续影响: list[Effect]
    不确定事项: list[Text]


class Direction(StrictModel):
    视角: Text
    停点: Text
    行动序列: list[Step]
    后续影响: list[Effect]
    不确定事项: list[Text]


class Initial(Proposal):
    可选行动: list[Step]
    比较项: Pointer


class Decline(StrictModel):
    决定: Literal["按原意写"]


class Another(StrictModel):
    决定: Literal["另提一案"]
    比较项: Direction


def core(reply):
    values = reply.model_dump(exclude={"比较项", "可选行动"})
    return Proposal(
        **values,
        可选行动=[
            Option(
                选择=s.行动,
                适用条件=canonical([[d.model_dump() for d in group] for group in s.成立条件])
                if s.成立条件
                else "无",
            )
            for s in reply.可选行动
        ],
    )


def expand(reply):
    if isinstance(reply, Decline):
        return None
    if isinstance(reply, Another):
        return reply.比较项
    data = reply.比较项
    check(data.场序 <= len(reply.场次与候选材料编号), "unknown_scene")
    scene = reply.场次与候选材料编号[data.场序 - 1]
    numbers = {}
    sequence = []
    for i, ptr in enumerate(data.行动序列, 1):
        items = getattr(reply, ptr.来源)
        check(ptr.序号 <= len(items), "unknown_step")
        item = items[ptr.序号 - 1]
        if ptr.来源 == "可选行动":
            sequence.append(item)
            continue

        def resolve(value):
            if not value.startswith("结果:"):
                return value
            parts = value.split(":")
            check(len(parts) == 3 and parts[1] in numbers, "wrong_result")
            return f"结果:{numbers[parts[1]]}:{parts[2]}"

        conditions = [
            [Condition(引用=resolve(d.引用), 条件=d.条件) for d in route] for route in item.前提
        ]
        sequence.append(
            Step(
                行动=item.行动.描述,
                执行者=item.执行者,
                对象=item.对象,
                成立条件=conditions,
                直接结果=item.预期结果,
                本书依据=[k for k in item.依据 if k != "拟议"],
            )
        )
        numbers[item.行动.简称] = i
    check(len({(p.来源, p.序号) for p in data.行动序列}) == len(sequence), "repeated_step")
    return Direction(
        视角=scene.视角,
        停点=scene.停点,
        行动序列=sequence,
        后续影响=data.后续影响,
        不确定事项=data.不确定事项,
    )


def verify(value, aliases, focus, *, facts=()):
    seq = value.行动序列
    check(any(focus in a.本书依据 for a in seq), "different_topic")
    for i, a in enumerate(seq, 1):
        check(a.执行者 and a.本书依据 and set(a.本书依据) <= aliases, "unshared_evidence")
        for route in a.成立条件:
            check(route, "empty_route")
            for d in route:
                if d.引用 in facts and d.引用 in aliases:
                    continue
                match = re.fullmatch(r"结果:([1-9][0-9]{0,17}):([1-9][0-9]{0,17})", d.引用)
                check(match, "unknown_premise")
                n, r = map(int, match.groups())
                check(n < i and r <= len(seq[n - 1].直接结果), "wrong_result")
    for entry in value.后续影响:
        check(
            entry.行动序号 <= len(seq) and entry.依据 and set(entry.依据) <= aliases, "wrong_effect"
        )
