"""One reader, one edition, one strictly limited set of readable intervals."""

from typing import Literal

from pydantic import Field

from novel.core.rights.policy import require
from novel.gateway.schema import StrictModel
from novel.learning.question.protocol import Text
from novel.library.evidence.checks import excerpts
from novel.library.read.windows import normalize
from novel.library.selection.protocol import Number, Proof, Range
from novel.library.selection.review import ranges


class Claim(StrictModel):
    判断: Text
    依据: list[Proof] = Field(min_length=1)
    复查段: list[Number]


class Batch(StrictModel):
    已读范围: list[Range] = Field(min_length=1)
    连读原段: list[Range] = Field(min_length=1)
    仍可成立的解释: list[Claim]
    未解或跳过处: list[Text]
    接续位置: Text


class Merge(StrictModel):
    重读范围: list[Range] = Field(min_length=1)
    原句依据: list[Proof] = Field(min_length=1)
    未读处: list[Range]
    反例: list[Proof]
    处理: Literal["可用", "局部", "撤例", "补读"]
    补读范围: list[Range]
    遗漏影响: str


def proofs(value):
    if isinstance(value, Batch):
        return [piece for claim in value.仍可成立的解释 for piece in claim.依据]
    return value.原句依据 + value.反例


class Check:
    def __init__(self, source, opened, *, prior=(), next_at=None, required=()):
        self.source = source
        self.opened = opened
        self.prior = prior
        self.next_at = next_at
        self.required = required

    def plans(self):
        return ((self.source.part.ref, self.opened),)

    def bind(self, reading):
        require(tuple(s.bounds for s in reading.selections) == self.opened, "wrong_reading")
        self.text = tuple(excerpts(c) for c in reading.citations)

    def verified(self, value, number, windows):
        read = value.已读范围 if isinstance(value, Batch) else value.重读范围
        return ranges(read), tuple(dict.fromkeys(p.window() for p in proofs(value)))

    def _proof(self, piece, shown):
        require(piece.候选号 == self.source.part.ref.number)
        require(any(w.covers(piece.window()) for w in shown))
        for text in self.text:
            if piece.段号 in text:
                start, line = text[piece.段号]
                pos = piece.起点 - start
                if pos >= 0 and line[pos : pos + len(piece.原句)] == piece.原句:
                    return True
        return False

    def check(self, value):
        catalog = self.source.catalog
        try:
            available = normalize(catalog, self.source.part.windows, self.opened)
            if isinstance(value, Batch):
                require(value.接续位置 == self.next_at, "wrong_resume")
                read = normalize(catalog, available, ranges(value.已读范围))
                shown = normalize(catalog, read, ranges(value.连读原段))
                require(any(w.covers(self.opened[-1]) for w in shown), "missing_responsibility")
                for claim in value.仍可成立的解释:
                    for n in claim.复查段:
                        require(any(w.first <= n <= w.last for w in self.prior), "unread_history")
            else:
                shown = normalize(catalog, available, ranges(value.重读范围))
                require(
                    all(any(w.covers(p) for w in shown) for p in self.required), "missing_recheck"
                )
                if value.未读处:
                    unconfirmed = normalize(catalog, self.source.part.windows, ranges(value.未读处))
                    require(
                        all(
                            (a.last, a.end) <= (b.first, b.start)
                            or (b.last, b.end) <= (a.first, a.start)
                            for a in shown
                            for b in unconfirmed
                        )
                    )
                require(bool(value.补读范围) == (value.处理 == "补读"))
                require(value.处理 != "可用" or not value.未读处)
                require(value.处理 == "可用" or value.遗漏影响.strip())
                if value.补读范围:
                    requested = normalize(catalog, self.source.allowed, ranges(value.补读范围))
                    require(
                        any(
                            not any(w.covers(p) for w in self.source.part.windows)
                            for p in requested
                        )
                    )
            return all(self._proof(p, shown) for p in proofs(value))
        except (ValueError, IndexError):
            return False
