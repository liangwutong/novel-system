"""Shared action shape for P01, P03 and the required part of P07."""

from typing import Annotated, Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.gateway.schema import StrictModel


class Label(StrictModel):
    简称: Text = Field(description="案内唯一，不用冒号。")
    描述: Text


# JSON mode renders list examples from the item, not the container.
Target = Annotated[
    Text, Field(description="行动直接作用的对象。交付时只填所交之物的实体号，收件人仅列入受众。")
]
Actor = Annotated[
    Text,
    Field(
        description="各主体、对象和受众用实体N（保留实体两字，不用裸数字）或拟议人物:称呼。拟议类别还可用势力、物件、地点或规则。远期未知填待证。"
    ),
]


class Result(StrictModel):
    对象: list[Target]
    动作: Text = Field(
        description="行动方要做的动作，沿用已明确的动作用语。结果是否达成另看完成标准。"
    )
    完成标准: Text
    场合: Text
    受众: list[Text]


class Premise(StrictModel):
    引用: Text = Field(
        description="记录N、要求N、结果:行动简称:项号，或上案:版本:行动号:项号。项号从1起。"
    )
    条件: Text = Field(description="使用时仍需成立的条件。无额外条件填无。")


class Changes(StrictModel):
    办法: bool
    对象: bool
    执行者: bool
    可变处: Text = Field(description="仅列可调整的部分，均不可改时逐字填无。")
    保留边界: Text = Field(
        description="仅写本场可明示且必须保留的条件。自拟行动优先写明实际结果，留出具体手法。确需锁定自拟做法时，用同一条本场可见整句作行动描述和保留边界，不含幕后理由。委托指定的固定做法须有获准原句。"
    )
    类别: Literal["普通", "改道", "多线", "关系", "重现"]


class Action(StrictModel):
    行动: Label
    执行者: list[Actor]
    对象: list[Target]
    预期结果: list[Result]
    前提: list[list[Premise]] = Field(description="组内全部成立，各组择一。无额外前提给空列表。")
    最迟核对处: Text = Field(description="只填第N章、先于:行动简称或未定，不附标点和核对方法。")
    依据: list[Text] = Field(description="记录N、要求N、上案:版本:行动号:项号。自拟处标拟议。")
    可改范围: Changes


class Goal(StrictModel):
    主体: Text
    事项: Text
    时段: Text
    期望结果: Text
    可支配条件: Text
    不可接受代价: Text
    让步条件: Text
    性质: Literal["有据", "推测"]
    依据: list[Number]
    关联行动: list[Text]


class Issue(StrictModel):
    类别: Literal["长期问题", "读者关切"]
    主体: Text
    对象: list[Text]
    命题: Text
    关联要求: list[Number]
    阶段: Literal["待展开", "推进中", "部分解决", "保留开放"]
    依据: list[Number]
    未决层次: Text
    复查条件: Text
    预定落点: Text
    受众: list[Text]


class Candidate(StrictModel):
    actions: list[Action]
    near: list[Number]
    goals: list[Goal]
    issues: list[Issue]
    parents: list[Number]
