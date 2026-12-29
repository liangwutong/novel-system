"""The parent owns IDs, readable inputs and change boundaries. B03/P04 only propose."""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field

from novel.core.material import Citation
from novel.gateway.schema import StrictModel
from novel.gateway.tools.protocol import Proceed, Read, Return, Text
from novel.memory.inquiry import Outcome, Topic
from novel.prompts import load_registry

LOOK = "查本书"
READ = "回读原段"
ASK = "申请子任务"
ROLES = {"查证": "W02", "学习": "L04", "设计": "P05", "合并": "P06"}


@dataclass(frozen=True, slots=True)
class Brief:
    objective: str
    question: str
    decision: str
    acceptance: str
    editable: tuple[str, ...]
    topic: Topic | None = field(default=None, repr=False)
    evidence: tuple[Citation, ...] = field(default=(), repr=False)
    learning: bool = False
    independent: str = field(default="", repr=False)

    @property
    def materials(self):
        hits = tuple(h.citation for h in self.topic.known) if self.topic else ()
        return tuple(dict.fromkeys(hits + self.evidence))


@dataclass(frozen=True, slots=True)
class Node:
    number: int
    task: int
    role: str
    data: dict = field(repr=False)


@dataclass(frozen=True, slots=True)
class Plan:
    action: str
    reason: str = field(default="", repr=False)
    nodes: tuple[Node, ...] = ()
    merge: int | None = None
    reused: int | None = None
    evidence: Outcome | None = field(default=None, repr=False)


class Ask(StrictModel):
    决定: Literal["申请子任务"]
    事项: Text
    前提: list[Text] = Field(min_length=1, description="取可见原段的 M 编号或任务")
    决定内容: Text
    交付物: Text
    可改范围: list[Text] = Field(min_length=1)
    验收条件: Text


class Look(StrictModel):
    决定: Literal["查本书"]
    对象: Text
    具体问题: Text
    用途: Text
    已有线索: str


def options(tools):
    return (
        Proceed,
        Return,
        *({"查本书": Look, "回读原段": Read, "申请子任务": Ask}[t] for t in tools),
    )


class Scope(StrictModel):
    局部序号: int = Field(ge=1, le=6)
    问题: Text
    输入: list[Text] = Field(min_length=1, description="只取父请求已列出的材料编号")
    前置序号: list[int]
    交付物: Text
    核验条件: Text
    影响范围: list[Text] = Field(min_length=1)
    是否可跳过: bool


class Proof(Scope):
    操作: Literal["查证"]


class Learn(Scope):
    操作: Literal["学习"]


class Design(Scope):
    操作: Literal["设计"]
    卡号: Text
    影响类型: Literal["普通", "多线汇合", "跨卷成长", "关系转折", "换段", "收束"]


class Reuse(StrictModel):
    决定: Literal["复用"]
    理由: Text
    成果号: Text


class Need(StrictModel):
    决定: Literal["补证"]
    理由: Text
    对象: Text
    问题: Text
    范围: list[Text] = Field(min_length=1)
    用途: Text


class Direct(StrictModel):
    决定: Literal["直接设计"]
    理由: Text
    设计项: Design


class Divide(StrictModel):
    决定: Literal["拆分"]
    理由: Text
    条目: list[Annotated[Proof | Learn | Design, Field(discriminator="操作")]] = Field(
        min_length=2, max_length=6
    )


def catalog():
    return {k: v.title for k, v in load_registry().cards.items() if k.startswith("S")}
