"""Blind trial reading. The answer cannot contain an edited passage."""

from typing import Literal

from pydantic import TypeAdapter

from novel.book.extract.protocol import Text
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.verify.reading.protocol import Dispute

KEY = RoundKey("W05", "trial")


class Choice(StrictModel):
    甲引句: Text
    乙引句: Text
    决定性差别: Text


class A(Choice):
    决定: Literal["甲"]


class B(Choice):
    决定: Literal["乙"]


class Tie(Choice):
    决定: Literal["均可"]


CASES = A, B, Tie, Dispute
ANSWER = TypeAdapter(A | B | Tie | Dispute)


def decide(answer, pair, *, reverse=None):
    """Return a displayed index, 'tie' or the displayed indices needing independent checks."""
    for q, text in zip((answer.甲引句, answer.乙引句), pair, strict=True):
        check(
            q.strip()
            and "\n" not in q
            and "\r" not in q
            and text.find(q) >= 0
            and text.find(q) == text.rfind(q),
            "wrong_trial_quote",
        )
    check(answer.决定性差别.strip(), "missing_trial_reason")
    if isinstance(answer, Dispute):
        return {"甲": (0,), "乙": (1,), "两稿": (0, 1)}[answer.争议位置]
    if (
        answer.决定 == "均可"
        or (answer.甲引句 in pair[1] and answer.乙引句 in pair[0])
        or answer.决定性差别.strip() in ("无", "未说明", "不确定", "待证")
    ):
        return "tie"
    index = int(answer.决定 == "乙")
    if reverse is not None:
        other = decide(reverse, pair[::-1])
        if isinstance(other, tuple):
            return tuple(1 - i for i in other)
        if other != 1 - index:
            return "tie"
    return index


def blocks(work, entries, task):
    a, b = (e.report.draft for e in entries)
    s = a.scene
    check(
        (s.start, s.stop, a.job.viewpoint) == (b.scene.start, b.scene.stop, b.job.viewpoint),
        "unequal_trial_range",
    )

    def common(d):
        return tuple(
            (v.slot, v.text)
            for v in d._packet(work.writer).compiled.manifest
            if v.slot in ("现场", "规则", "本书原段")
            and v.purpose in (None, "review")
            and (v.audience is None or "W05" in v.audience)
        )

    shared = set(common(b))
    shared_text = [text for slot, text in common(a) if (slot, text) in shared]
    origin = RecordRef(work.flow.b, "盲读", task, 1)

    def block(slot, text):
        return Block(slot, text, origin, "anonymous")

    return (
        block(
            "任务", s.required if s.required == b.scene.required else f"从{s.start}写至{s.stop}。"
        ),
        block("视角", a.job.viewpoint),
        block("共同上下文", s.start),
        block("匿名片段", "甲\n" + entries[0].text),
        block("匿名片段", "乙\n" + entries[1].text),
        block("所知", "\n".join(shared_text) or "限共同起点和本场已见已闻。"),
        block("悬念", "截至" + s.stop + "，不提前揭晓后事。"),
    )
