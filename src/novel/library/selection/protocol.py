"""Only positions, exact anchors and an anonymous question can address the learning corpus."""

from typing import Annotated, Literal

from pydantic import Field

from novel.core.rights import Window
from novel.gateway.schema import StrictModel
from novel.learning.question.protocol import Span, Text

Number = Annotated[int, Field(ge=1)]
Offset = Annotated[int, Field(ge=0)]


class Range(StrictModel):
    起段: Number
    起点: Offset
    止段: Number
    止点: Number

    def window(self):
        return Window(self.起段, self.起点, self.止段, self.止点)


class Search(StrictModel):
    决定: Literal["查范例"]
    新问法: Text
    原范围: Span
    排除项: list[Number]


class Expand(StrictModel):
    决定: Literal["扩读原作"]
    候选号: Number
    范围: list[Range] = Field(min_length=1)
    所缺: Text


class Stop(StrictModel):
    决定: Literal["结束取材"]


class End(StrictModel):
    段号: Number
    止点: Offset


class Choice(StrictModel):
    候选号: Number
    顺序: Number
    连读范围: list[Range] = Field(min_length=1)
    避用处: list[Text] = Field(min_length=1)
    点读问题: str
    停读位置: list[End] = Field(max_length=1)
    停读理由: str

    @property
    def stop(self):
        if self.停读位置:
            p = self.停读位置[0]
            return p.段号, p.止点
        return None


class Proof(StrictModel):
    候选号: Number
    段号: Number
    起点: Offset
    原句: Text

    def window(self):
        return Window(self.段号, self.起点, self.段号, self.起点 + len(self.原句))


class Pair(StrictModel):
    候选号: Number
    前提: Text
    可选行动: list[Text] = Field(min_length=2)
    实际选择: Text
    代价: Text
    后续影响: Text
    选择依据: Proof
    后果依据: Proof


class Empty(StrictModel):
    结论: Literal["无合适材料"]
    原段依据: list[Proof]
    取舍理由: Text
    缺口: list[Text]


class Chosen(StrictModel):
    结论: Literal["可用"]
    原段依据: list[Proof]
    取舍理由: Text
    缺口: list[Text]
    选段: list[Choice] = Field(min_length=1, max_length=2)
    对读: list[Pair]
