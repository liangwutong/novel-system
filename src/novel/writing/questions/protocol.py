"""W03 has one set of tagged fields for compilation and subsequent decision handling."""

from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Text
from novel.gateway.approval.document import Citation
from novel.gateway.schema import StrictModel


class Write(StrictModel):
    决定: Literal["可以执笔"]


class Recall(StrictModel):
    决定: Literal["补查前情"]
    目标问题号: Text
    对象: Text
    旧事: Text
    用途: Text


class Example(StrictModel):
    决定: Literal["请求范例"]
    目标问题号: Text
    原打算: Text
    可变处: Text
    阅读问题: Text


class Plan(StrictModel):
    决定: Literal["提请规划"]
    目标问题号: Text
    设定: Text
    影响: Text
    能否绕开: bool


class Return(StrictModel):
    决定: Literal["退回任务"]
    目标问题号: Text
    退回原因: Text
    依据: list[Citation] = Field(min_length=1)


ANSWERS = (Write, Recall, Example, Plan, Return)
