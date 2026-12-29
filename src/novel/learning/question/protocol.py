"""Only the four approved fields pass from the book to the learning service."""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field

from novel.core.material import Request
from novel.core.material.model import check, digest, number
from novel.gateway.schema import StrictModel
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

Text = Annotated[str, Field(pattern=r"\S")]


class Continue(StrictModel):
    决定: Literal["直接继续"]


class Lookup(StrictModel):
    决定: Literal["先查本书"]
    对象: Text
    问题: Text


class Span(StrictModel):
    起: Text
    止: Text
    粒度: Literal["对话", "场景", "连续场景", "章节", "跨卷过程", "完整过程"]


class Example(StrictModel):
    决定: Literal["请求范例"]
    眼前写法: Text
    关系与处境: Text
    需读范围: Span
    回避条件: Text


@dataclass(frozen=True, slots=True)
class Permit:
    token: str = field(repr=False)
    queries: int
    reads: int

    def __post_init__(self):
        digest(self.token)
        number(self.queries)
        number(self.reads)

    @property
    def budget(self):
        return {"查询": self.queries, "选读": self.reads}


@dataclass(frozen=True, slots=True)
class Topic:
    parent: Request
    decision: str
    stage: str
    purpose: str
    viewpoint: str
    chapter: int
    cutoff: int
    moment: int
    task: Block
    basis: tuple[Block, ...]
    choice: Block
    limits: Block
    restricted: tuple[str, ...] = field(repr=False)
    impact: int = 0
    triggered_by: str = "默认"
    mutable: bool = True
    drafted: bool = True
    event: str = ""
    revisit: bool = False
    sample: bool = True
    changed: bool = False
    explicit: bool = False
    first: bool = False

    def __post_init__(self):
        check(
            self.stage in ("开书", "开卷", "卷内滚动", "重大专项", "关键章", "语体", "规划", "执笔")
            and self.triggered_by in ("默认", "B03", "P04", "W03"),
            "invalid_stage",
        )
        check(
            self.purpose in ("规划", "主笔") and self.decision.strip() and self.viewpoint.strip(),
            "invalid_target",
        )
        for n in (self.chapter, self.cutoff, self.moment, self.impact):
            number(n)
        check(
            self.basis
            and self.task.slot == "任务"
            and self.choice.slot == "可变处"
            and self.limits.slot == "外查限制"
            and all(b.slot == "本书依据" for b in self.basis),
            "question_materials",
        )
        check(
            all(
                b.trim == "keep" and (self.purpose != "主笔" or b.scope == "visible")
                for b in self.blocks
            ),
            "private_writer_request",
        )

    @property
    def blocks(self):
        return (self.task, *self.basis, self.choice, self.limits)

    def scope(self, permit=None):
        # An explicit and a default trigger can share an otherwise identical pending decision.
        content = (
            replace(self.parent, request_id="topic").fingerprint,
            self.decision,
            self.stage,
            self.event,
            self.purpose,
            self.viewpoint,
            self.chapter,
            self.cutoff,
            self.moment,
            [asdict(x) for x in self.blocks],
            self.restricted,
            permit.token if permit else None,
        )
        return sha256(canonical(content).encode()).hexdigest()


def trigger(topic):
    if not topic.mutable:
        return False
    if topic.triggered_by != "默认":
        return (
            topic.triggered_by == "W03"
            if topic.purpose == "主笔"
            else topic.triggered_by in ("B03", "P04")
        )
    if topic.stage == "语体":
        return not topic.sample and (topic.changed or (topic.first and topic.explicit))
    return topic.drafted and (
        topic.stage in ("开书", "开卷")
        or topic.stage == "重大专项"
        and topic.event in {"汇合", "换段", "收束", "跨卷成长", "关系转折"}
        or topic.stage == "关键章"
        and topic.revisit
    )


def choose(topics):
    return max((t for t in topics if trigger(t)), key=lambda t: t.impact, default=None)


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def safe(value, topic):
    # Check the joint disclosure, including the avoidance clause. A second, semantic
    # check of the actual bytes is still required even if no literal was found.
    text = _fold(
        "".join(
            [
                value.眼前写法,
                value.关系与处境,
                value.需读范围.起,
                value.需读范围.止,
                value.需读范围.粒度,
                value.回避条件,
            ]
        )
    )
    # Explicit counts or structural coordinates, not an idiom such as 一字未说.
    digit = r"[0-9零〇一二三四五六七八九十百千万亿两]"
    if re.search(
        rf"(?:第|共|全书|总计){digit}+[卷章字]|(?:[0-9十百千万亿]|{digit}{{2,}})[章卷字]", text
    ):
        return False
    return not any(_fold(s) and _fold(s) in text for s in topic.restricted)


def render(value, permit, anonymous):
    obj = value.model_dump(exclude={"决定"})
    obj.update(匿名请求号=anonymous, 用途凭证=permit.token, 预算=permit.budget)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
