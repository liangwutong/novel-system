"""The selection order uses only approved words and public positions. No private tie-breaks."""

from dataclasses import dataclass, replace
from itertools import groupby

from novel.core.material.model import check, number
from novel.prompts.compile import Block
from novel.prompts.compile.materials import visible

CATEGORIES = ("范围争议", "前情疑点", "写法选择")


@dataclass(frozen=True)
class Event:
    kind: str
    source: int
    revision: int
    ordinal: int


@dataclass(frozen=True)
class Access:
    viewpoint: str
    actions: tuple[str, ...]
    proof: str
    purpose: str = "writer"
    role: str = "W03"


@dataclass(frozen=True, repr=False)
class Signal:
    source: int | Event
    scene: int
    category: str
    subject: str
    focus: str
    effect: str
    evidence: tuple[int, ...]
    access: Access
    matter: str = ""
    resolved: bool = False
    optional: bool = True
    new_setting: bool = False
    binding: str = ""


@dataclass(frozen=True, repr=False)
class Inputs:
    scenes: tuple[int, ...]
    turn: int
    hard: str
    learning: str
    signals: tuple[Signal, ...]
    reads: int = 0
    examples: int = 0
    revision: int = 1
    receipts: tuple[Block, ...] = ()


@dataclass(frozen=True)
class Item:
    question_id: int
    alias: str
    scene: int
    category: str
    subject: str
    focus: str
    effect: str
    evidence: tuple[int, ...]
    actions: tuple[str, ...]

    @property
    def question(self):
        template = {
            "范围争议": "“{}”的许可边界是否需要澄清？",
            "前情疑点": "落笔前是否需要回读与“{}”有关的前情？",
            "写法选择": "怎样处理“{}”的呈现方式？",
        }
        return (
            self.focus if self.focus.endswith("？") else template[self.category].format(self.focus)
        )

    def order(self):
        return (
            CATEGORIES.index(self.category),
            self.scene,
            self.evidence[0],
            self.subject,
            self.question,
            self.effect,
            self.actions,
            self.evidence,
        )


def preflight(writer, data):
    check(data.hard == "已核", "required_evidence")
    check(data.learning in ("无须学习", "已跳过", "已完成"), "learning_pending")
    check(
        writer.schema.key.card in ("W04", "V04")
        and writer.request.branch
        and data.scenes
        and writer.scene == data.scenes[0]
        and tuple(sorted(set(data.scenes))) == data.scenes,
        "question_scope",
    )
    for n in (*data.scenes, data.turn, data.revision):
        number(n, 1)
    number(data.reads)
    number(data.examples)
    if writer.schema.key.card == "V04" or writer.schema.key.mode == "trial":
        check(writer.external is None and data.learning != "已完成", "example_forbidden")
    for s in data.signals:
        number(s.scene, 1)
        check(
            s.scene in data.scenes and s.category in CATEGORIES and s.optional is True,
            "unconfirmed_option",
        )
        if isinstance(s.source, Event):
            check(
                s.source.kind in ("前场变化", "称谓歧义", "修订接缝")
                and (s.source.kind != "修订接缝" or writer.schema.key.card == "V04"),
                "question_event",
            )
            for n in (s.source.source, s.source.revision, s.source.ordinal):
                number(n, 1)
        else:
            number(s.source, 1)


def _actions(s, writer, data):
    candidates = []
    if s.category == "前情疑点" and data.reads:
        candidates.append("补查前情")
    if s.category == "写法选择" and data.examples and writer.schema.key.card == "W04":
        candidates.append("请求范例")
    if s.new_setting:
        candidates.append("提请规划")
    if s.category == "范围争议":
        candidates.append("退回任务")
    return tuple(
        a
        for a in candidates
        if a in s.access.actions and (writer.schema.key.mode != "trial" or a == "退回任务")
    )


def readable(writer, key, blocks):
    return all(
        b.scope == "visible"
        and b.trim == "keep"
        and visible(writer.request, key, (b,), "writer", writer.cutoff, writer.moment) == (b,)
        for b in blocks
    )


def select(writer, key, data, numbered, *, manifest):
    """Separate same-event redelivery, positive identity, and visible ambiguity."""
    options = []
    skipped = {}
    for qid, s in numbered.items():
        if s.resolved:
            check(
                any(
                    b.slot == "回执" and b.reason == s.access.proof and readable(writer, key, (b,))
                    for b in data.receipts
                ),
                "missing_resolution",
            )
            skipped[qid] = (qid, "已解决")
            continue
        grant = s.access
        if not (
            grant.viewpoint == writer.viewpoint
            and grant.purpose == "writer"
            and grant.role == "W03"
            and grant.proof.strip()
        ):
            skipped[qid] = (qid, "无权")
            continue
        check(
            s.evidence
            and tuple(sorted(set(s.evidence))) == s.evidence
            and all(type(i) is int and 0 < i <= len(writer.blocks) for i in s.evidence),
            "question_evidence",
        )
        sources = tuple(writer.blocks[i - 1] for i in s.evidence)
        if any(b not in manifest for b in sources) or not readable(writer, key, sources):
            skipped[qid] = (qid, "不可见")
            continue
        check(
            all(
                word.strip() and any(word in b.text for b in sources)
                for word in (s.subject, s.focus, s.effect)
            ),
            "private_question",
        )
        actions = _actions(s, writer, data)
        if not actions:
            skipped[qid] = (qid, "无操作")
            continue
        options.append(
            Item(qid, "", s.scene, s.category, s.subject, s.focus, s.effect, s.evidence, actions)
        )
    ordered = []
    for _, group in groupby(sorted(options, key=Item.order), key=Item.order):
        first, *others = group
        if others:
            base = numbered[first.question_id]
            if not base.matter or any(
                replace(numbered[x.question_id], source=base.source) != base for x in others
            ):
                for item in (first, *others):
                    skipped[item.question_id] = (item.question_id, "不可区分")
                continue
            for item in others:
                skipped[item.question_id] = (first.question_id, "同题")
        ordered.append(first)
    return ordered, skipped
