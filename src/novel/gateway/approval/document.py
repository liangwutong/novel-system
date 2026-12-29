"""W01. Strict object schema, per-item references and the original visible message pair."""

from typing import Annotated, Literal

from pydantic import Field

from novel.core.material import RecordRef
from novel.gateway.schema import ReplyError, StrictModel
from novel.prompts.compile import Block


class Citation(StrictModel):
    材料别号: str
    段号: int = Field(ge=1)
    引句: str


class Allowed(StrictModel):
    范围: str
    决定: Literal["可发送"]


class Rewrite(StrictModel):
    范围: str
    决定: Literal["需改写"]
    原句: list[Citation]
    依据: list[Citation]
    最小处置: str
    复查条件: str


class Missing(Rewrite):
    决定: Literal["需补证"]


class Verdicts(StrictModel):
    条目: list[Annotated[Allowed | Rewrite | Missing, Field(discriminator="决定")]]


def envelope(request, items):
    """Text is carried exactly as compiled. Only the reviewer sees the outer instructions."""
    receivers, times, purposes, bodies = [], [], [], []
    for i, (job, packet) in enumerate(items, 1):
        who = job.receiver
        alias = f"件{i}"
        receivers.append(
            f"{alias}　{who.role}　{who.provider}　{who.region}　{packet.wire.route.model}"
        )
        purposes.append(f"{alias}　{job.purpose}")
        times.append(
            f"{alias}　第{job.chapter}章第{job.scene}场　{job.viewpoint}　叙述截止{job.cutoff}　故事时点{job.moment}"
        )
        bodies.append(f"{alias}工具\n" + ("、".join(packet.compiled.tools) or "无"))
        for name, text in (("系统", packet.compiled.system), ("消息", packet.compiled.user)):
            bodies.append(f"{alias}{name}（UTF-8 共{len(text.encode())}字节）\n{text}")
    purposes.append(
        "按件号顺序逐件返回。材料别号使用件号加系统、消息或工具，或用限制、私有依据、既发材料1等。各材料按内容换行计段，从1开始，标题与字节数除外。"
    )
    slots = (("接收端", receivers), ("用途", purposes), ("双时点", times), ("完整拟发件", bodies))
    return tuple(
        Block(
            slot,
            "\n".join(lines),
            RecordRef(request.book_id, "审件", request.task_id, k),
            "private",
        )
        for k, (slot, lines) in enumerate(slots, 1)
    )


def verified(job, value):
    texts = {b.slot: b.text for b in job.blocks[4:6]}
    texts.update({f"既发材料{i}": b.text for i, b in enumerate(job.blocks[6:], 1) if b.reason})
    originals = []
    for i, (_, packet) in enumerate(job.review_items, 1):
        names = (f"件{i}系统", f"件{i}消息", f"件{i}工具")
        texts[names[0]], texts[names[1]] = packet.compiled.system, packet.compiled.user
        texts[names[2]] = "、".join(packet.compiled.tools) or "无"
        originals.append(names)

    items = [{b.slot for b in packet.compiled.manifest} for _, packet in job.review_items]
    problem = _problem(value, texts, originals, items)
    if problem:
        raise ReplyError(problem, "semantic")
    return True


def verified_texts(value, texts, originals, items):
    return _problem(value, texts, originals, items) is None


def _problem(value, texts, originals, items):
    if type(value) is not Verdicts or len(value.条目) != len(originals):
        return "review_count"

    def matches(citation):
        lines = texts.get(citation.材料别号, "").splitlines()
        return (
            citation.引句.strip()
            and citation.段号 <= len(lines)
            and lines[citation.段号 - 1].count(citation.引句) == 1
        )

    for i, item in enumerate(value.条目, 1):
        if item.范围 != f"件{i}":
            return "review_scope"
        if isinstance(item, Allowed):
            continue
        if not (item.依据 and item.最小处置.strip() and item.复查条件.strip()):
            return "review_reason"
        if any(q.材料别号 not in originals[i - 1] for q in item.原句):
            return "review_source"
        if not all(matches(q) for q in (*item.原句, *item.依据)):
            return "review_quote"
        if not item.原句:
            slots = items[i - 1]
            if not any(
                slot in item.最小处置
                for slot in slots | {"工具", "系统", "消息", "限制", "私有依据", "既发材料"}
            ):
                return "review_slot"
    return None
