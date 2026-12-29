"""W06 names one difficulty. W05 sees only the two pieces and their shared task."""

from typing import Literal

from pydantic import Field, TypeAdapter

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.prompts import RoundKey


class Quote(StrictModel):
    段号: Number
    引句: Text


class Keep(StrictModel):
    决定: Literal["保留"]


class Escalate(StrictModel):
    决定: Literal["转核验"]
    原句: Quote
    疑点: Text


class Try(StrictModel):
    决定: Literal["试改"]
    原句: Quote
    前后依据: list[Quote] = Field(min_length=1)
    可能误读: Text
    应保留的意思和语气: Text
    最小范围: Quote
    通过条件: Text


class Effect(StrictModel):
    原误读: Literal["存在", "已排除", "不确定"]
    损失或变化: list[
        Literal["事件", "语义", "承诺强度", "所知", "态度", "声音", "言外之意", "未能确认"]
    ]


class Choice(StrictModel):
    甲引句: Text
    乙引句: Text
    决定性差别: Text
    甲阅读: Effect
    乙阅读: Effect


class A(Choice):
    决定: Literal["甲"]


class B(Choice):
    决定: Literal["乙"]


class Tie(Choice):
    决定: Literal["均可"]


class Dispute(StrictModel):
    决定: Literal["需复核"]
    甲引句: Text
    乙引句: Text
    决定性差别: Text
    争议位置: Literal["甲", "乙", "两稿"]


W06 = RoundKey("W06")
W05 = RoundKey("W05", "revision")
MODELS = {"W06": (Keep, Try, Escalate), "W05": (A, B, Tie, Dispute)}


def parse(card, raw):
    model = Keep | Try | Escalate if card == "W06" else A | B | Tie | Dispute
    return TypeAdapter(model).validate_json(raw, strict=True)


def choose(answer, pair, swap):
    """Anonymous order is input, never a preference. A tie keeps the pre-registered original."""
    for q, text in zip((answer.甲引句, answer.乙引句), pair, strict=True):
        check(text.find(q) >= 0 and text.find(q) == text.rfind(q), "wrong_reading_quote")
    if isinstance(answer, Dispute):
        return "recheck"
    new = "甲" if swap else "乙"
    before, after = (answer.乙阅读, answer.甲阅读) if swap else (answer.甲阅读, answer.乙阅读)
    if (
        answer.决定 != new
        or before.原误读 != "存在"
        or after.原误读 != "已排除"
        or after.损失或变化
        or answer.决定性差别.strip() in ("无", "待证", "未说明", "不确定")
        or (answer.甲引句 in pair[1] and answer.乙引句 in pair[0])
    ):
        return "original"
    return "verify"
