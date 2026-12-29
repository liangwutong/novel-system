"""W02 decides individual questions. Only the program may supply scope, evidence or balance."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Annotated, Literal

from pydantic import Field

from novel.core.material import Citation, RecordRef
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema, StrictModel
from novel.gateway.tools.protocol import Evidence, Text, decision_profile, require
from novel.memory.search import Hit, Query
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

LOOK = "查本书"
READ = "回读原段"
END = "结束判定"


@dataclass(frozen=True, slots=True)
class Topic:
    number: int
    question: str
    condition: str
    query: Query
    hard: bool = False
    coverage: tuple[tuple[int, int, int], ...] = ()
    known: tuple[Hit, ...] = ()
    anchors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Answer:
    number: int
    decision: str
    fact: str
    conclusion: str
    support: str
    citations: tuple[Citation, ...] = field(repr=False)
    excerpts: tuple[str, ...] = field(repr=False)
    gap: str
    impact: str
    alternate: str
    blocked: str


@dataclass(frozen=True, slots=True)
class Readback:
    number: int
    task: int
    operation: str
    positions: tuple[tuple[int, int], ...]
    status: str
    added: int


@dataclass(frozen=True, slots=True)
class Outcome:
    action: str
    answers: tuple[Answer, ...]
    readings: tuple[Readback, ...]
    _check_target: Callable[[Job], None] = field(repr=False, compare=False)

    def for_writer(self, job: Job):
        require(self.action == "reapprove" and job.schema.key.card == "W04", "wrong_handoff")
        self._check_target(job)
        extra = tuple(
            dict.fromkeys(
                Block("本书原段", q.quote, q)
                for a in self.answers
                if a.decision == "依据充分"
                for q in a.citations
            )
        )
        return replace(job, blocks=job.blocks + extra)


class Find(StrictModel):
    操作: Literal["查本书"]
    对象: Text
    问题: Text
    用途: Text
    已有线索: str
    新线索: Text


class Expand(StrictModel):
    操作: Literal["回读原段"]
    材料编号: Text
    起段偏移: int = Field(ge=-2, le=0)
    止段偏移: int = Field(ge=0, le=2)
    疑点: Text


class Base(StrictModel):
    题号: int
    已证内容: str
    引句位置: list[Evidence]
    缺口: str
    影响: Literal["无变化", "仅补证据", "改变前提"]


class Enough(Base):
    决定: Literal["依据充分"]
    可用结论: Text
    支持范围: Text


class Unknown(Base):
    决定: Literal["保留未知"]
    可行替代: str
    被卡前提: str


class More(Base):
    决定: Literal["继续查本书"]
    请求: Annotated[Find | Expand, Field(discriminator="操作")]


class Batch(StrictModel):
    操作: Literal["查本书", "回读原段", "结束判定"]
    条目: list[Annotated[Enough | Unknown | More, Field(discriminator="决定")]] = Field(
        min_length=1, max_length=3
    )


def materials(n, hits):
    return {f"Q{n}M{i}": h for i, h in enumerate(hits[n], 1)}


def verify(batch, topics, hits, tools):
    if len(batch.条目) != len(topics) or {r.题号 for r in batch.条目} != topics.keys():
        return False
    ops = {r.请求.操作 for r in batch.条目 if isinstance(r, More)}
    if (ops or {END}) != {batch.操作} or not ops <= set(tools):
        return False
    for row in batch.条目:
        evidence = materials(row.题号, hits)
        for mark in row.引句位置:
            hit = evidence.get(mark.材料编号)
            if not hit or hit.position[1] != mark.段号:
                return False
            text = hit.citation.quote
            if not text.find(mark.引句) == text.rfind(mark.引句) >= 0:
                return False
        if bool(row.已证内容.strip()) != bool(row.引句位置):
            return False
        if isinstance(row, Enough):
            cited = "\n".join(m.引句 for m in row.引句位置)
            if (
                not cited
                or row.缺口.strip()
                or any(w not in cited for w in topics[row.题号].anchors)
            ):
                return False
        elif not row.缺口.strip():
            return False
        elif isinstance(row, Unknown):
            if bool(row.可行替代.strip()) == bool(row.被卡前提.strip()):
                return False
        elif isinstance(row.请求, Expand):
            item = row.请求
            if item.材料编号 not in evidence or item.止段偏移 - item.起段偏移 > 2:
                return False
    return True


def answer(row, hits):
    evidence = materials(row.题号, hits)
    quotes = tuple(dict.fromkeys(evidence[m.材料编号].citation for m in row.引句位置))
    return Answer(
        row.题号,
        row.决定 if not isinstance(row, More) else "保留未知",
        row.已证内容,
        row.可用结论 if isinstance(row, Enough) else "",
        row.支持范围 if isinstance(row, Enough) else "",
        quotes,
        tuple(m.引句 for m in row.引句位置),
        row.缺口,
        row.影响,
        row.可行替代 if isinstance(row, Unknown) else "",
        row.被卡前提 if isinstance(row, Unknown) else row.缺口,
    )


def build(req, step, view, topics, hits, history, left, owner):
    key = RoundKey("W02", "review" if step > 1 else "main")
    ref = RecordRef(req.book_id, "查证", req.task_id, 1)

    def block(name, text):
        return Block(name, canonical(text), ref)

    goals = [
        dict(
            题号=n,
            本题=t.question,
            所需条件=t.condition,
            已有线索=t.query.text,
            硬前提=t.hard,
            原句辨别字=t.anchors,
        )
        for n, t in topics.items()
    ]
    who = "规划范围" if view.viewpoint is None else view.address or "视角人物"
    blocks = [
        block("题号", goals),
        block("视角", who),
        block("双时点", dict(叙述截止章=view.cutoff, 故事时点=view.day)),
    ]
    ids = {}
    for n in topics:
        for label, hit in materials(n, hits).items():
            ids.setdefault(hit.citation, []).append(
                dict(材料编号=label, 章号=hit.position[0], 段号=hit.position[1])
            )
    if not ids:
        blocks.append(block("依据", []))
    for cit, labels in ids.items():
        blocks.extend((block("依据", labels), Block("依据", cit.quote, cit)))
    blocks.extend((block("查询清单", history), block("余量", dict(剩余轮数=left, 最多题数=3))))
    if step > 1:
        blocks.append(block("实收结果", history[-1]))
    tools = () if not left else (LOOK, READ) if ids else (LOOK,)
    profile = decision_profile(owner.profiles.get(key), tools)
    schema = ReplySchema(key, Batch, selector="操作", route=owner.gateway.route_for(key, profile))
    return Job(
        req,
        schema,
        tuple(blocks),
        owner.receiver,
        "summary",
        who,
        view.cutoff,
        view.day or 0,
        tools=tools,
        profile=profile,
    )
