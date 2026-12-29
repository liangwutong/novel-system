"""Citations use the only visible edition. Neither model may name a hidden candidate."""

from typing import Annotated

from pydantic import Field

from novel.core.rights import Window
from novel.core.rights.policy import require
from novel.gateway.schema import StrictModel
from novel.learning.question.protocol import Text
from novel.library.evidence.checks import excerpts
from novel.library.selection.protocol import Number, Offset, Range
from novel.library.selection.review import ranges

Refs = Annotated[list[Number], Field(min_length=1)]


class Quote(StrictModel):
    段号: Number
    起点: Offset
    原句: Text

    def window(self):
        return Window(self.段号, self.起点, self.段号, self.起点 + len(self.原句))


class Fact(StrictModel):
    内容: Text
    依据: Refs


class Option(StrictModel):
    去向: Text
    限制: list[Number]
    依据: Refs


class First(StrictModel):
    已证事实: list[Fact]
    可选去向: list[Option]
    原句: list[Quote] = Field(min_length=1)
    回读位置: list[Range] = Field(min_length=1)


class Holds(StrictModel):
    去向号: Number
    依据: Refs


class Effect(StrictModel):
    人物: Text
    依据: Refs


class Change(Quote):
    所见变化: Text
    关联去向: list[Number]


class Follow(StrictModel):
    仍可成立: list[Holds]
    新增依据: list[Change]
    受影响者: list[Effect]
    连读范围: list[Range] = Field(min_length=1)


class Check:
    def __init__(self, ref, catalog, window, prefix, first=None):
        self.ref = ref
        self.catalog = catalog
        self.window = window
        self.prefix = prefix
        self.first = first

    def plans(self):
        return ((self.ref, (self.window,)),)

    def bind(self, reading):
        require(
            len(reading.selections) == 1 and reading.selections[0].bounds == self.window,
            "wrong_prefix",
        )
        self.text = excerpts(reading.citations[0])

    def verified(self, value, number, windows):
        pieces = value.新增依据 if self.first else value.原句
        return windows, tuple(dict.fromkeys(q.window() for q in pieces))

    def check(self, value):
        try:
            if self.first is None:
                intervals = ranges(value.回读位置)
                quotes = value.原句
                claims = value.已证事实 + value.可选去向
                require(
                    all(i <= len(value.已证事实) for option in value.可选去向 for i in option.限制)
                )
            else:
                intervals = ranges(value.连读范围)
                quotes = value.新增依据
                claims = value.仍可成立 + value.受影响者
                require(all(i.去向号 <= len(self.first.可选去向) for i in value.仍可成立))
                require(all(n <= len(self.first.可选去向) for q in quotes for n in q.关联去向))
                require(any(w.covers(q.window()) for q in self.first.原句 for w in intervals))
                require(
                    any((w.last, w.end) > (self.prefix.last, self.prefix.end) for w in intervals)
                )
            for w in intervals:
                self.catalog.check_window(w)
                require(self.window.covers(w))
            require(all(i <= len(quotes) for claim in claims for i in claim.依据))
            for q in quotes:
                if self.first:
                    require(
                        (q.段号, q.起点) >= (self.prefix.last, self.prefix.end), "not_new_evidence"
                    )
                require(any(w.covers(q.window()) for w in intervals))
                start, text = self.text[q.段号]
                pos = q.起点 - start
                require(pos >= 0 and text[pos : pos + len(q.原句)] == q.原句)
            return True
        except (KeyError, ValueError, IndexError):
            return False
