"""Freeze an optional W03 slate before the writer can be approved. No model calls here."""

from dataclasses import asdict, dataclass, replace

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.gateway.dispatch import Job
from novel.gateway.schema import ReplySchema
from novel.planning.book.materials import digest
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget, CompileError

from . import ledger
from .ledger import lookup
from .protocol import ANSWERS
from .selection import Access, Event, Inputs, Item, Signal, preflight, readable, select

__all__ = ["Access", "Batch", "Event", "Inputs", "Item", "Signal", "freeze", "lookup"]


@dataclass(frozen=True)
class Batch:
    revision: int
    prefix: str | None
    items: tuple[Item, ...]
    decision: Job | None
    packet: str
    writer_packet: str

    def prepare(self, gateway, review, *, profile=None):
        ((writer, original),) = review.review_items
        check(original.frozen.fingerprint == self.writer_packet, "wrong_writer")
        targets = (self.decision, writer) if self.decision else (writer,)
        history = review.blocks[6:] if review.blocks[6].reason else ()
        result = gateway.approval.prepare(
            gateway,
            review.request,
            targets,
            limits=review.blocks[4],
            basis=review.blocks[5],
            history=history,
            step=review.step,
            attempt=review.attempt,
            profile=profile if self.decision else review.profile,
        )
        packets = result.job.review_items
        check(
            packets[-1][1].frozen.fingerprint == self.writer_packet
            and packets[0][1].frozen.fingerprint == self.packet,
            "changed_questions",
        )
        if self.decision:
            gateway.service.db.read(lambda c: lookup(c, self.decision.request, self.packet))
        return result


def _blocks(writer, key, data, task, items):
    # Sources retain their original references for independent W03 and W01 permission checks.
    slots = {"任务"} if key.mode == "main" else {"问题", "修改范围", "通过条件"}
    orders = tuple(replace(b, slot="公开任务") for b in writer.blocks if b.slot in slots)
    seam = tuple(b for b in writer.blocks if b.slot == "接缝")
    positions = sorted({i for item in items for i in item.evidence})
    proof = tuple(replace(writer.blocks[i - 1], slot="原句") for i in positions)
    check(
        orders
        and seam
        and readable(writer, key, (*orders, *seam, *proof, *data.receipts))
        and all(b.slot == "回执" for b in data.receipts),
        "invisible_task",
    )
    origin = RecordRef(writer.request.book_id, "执笔清单", task, data.revision)
    lines = []
    available = set()
    for item in items:
        refs = "、".join(f"原句{positions.index(i) + 1}" for i in item.evidence)
        available.update(item.actions)
        lines.append(
            f"{item.alias}　第{item.scene}场　{item.category}　{item.question}"
            f"　焦点：{item.focus}　影响：{item.effect}　对象：{item.subject}　依据：{refs}　允许：{'、'.join(item.actions)}"
        )
    allowance = []
    if "补查前情" in available:
        allowance.append(f"补查前情余{data.reads}次")
    if "请求范例" in available:
        allowance.append(f"请求范例余{data.examples}次")
    return (
        *orders,
        Block("视角", writer.viewpoint, origin),
        *seam,
        Block("问题别号与动作", "\n".join(lines), origin),
        *proof,
        *(data.receipts or (Block("回执", "无相关回执。", origin),)),
        Block("余额", "；".join(allowance) or "本轮仅可选择一项决定。", origin),
        Block(
            "全局决定",
            "可以执笔；整单受阻时退回任务，目标问题号填“本次任务”。"
            "补查前情的对象、旧事、用途依次照抄所选题的对象、焦点、影响。"
            "请求范例的原打算、可变处、阅读问题依次照抄影响、焦点、问题。"
            "提请规划的设定、影响照抄焦点、影响。"
            "退回一题引该题所列原句，至少一处引句须包含焦点；整单退回须引受阻的公开任务要求。"
            "材料别号按区块名加从1开始的同栏序号填写，如公开任务1、原句1。段号从1开始。",
            origin,
        ),
    )


def _compile(gateway, writer, key, data, unit, task, prefix, ordered, budget, profile):
    if not ordered or task is None:
        return (), None, None
    check(prefix and task, "changed_questions")
    schema = ReplySchema(
        key, ANSWERS, route=(gateway.writer_gateway or gateway).route_for(key, profile)
    )
    options = tuple(replace(x, alias=f"{prefix}-{n}") for n, x in enumerate(ordered, 1))
    accepted = ((), None, None)
    # Try the whole set first. Only a window overflow may shorten this prefix.
    stop = end = len(options)
    while stop > len(accepted[0]):
        items = options[:stop]
        request = replace(
            writer.request,
            task_id=task,
            request_id=f"执笔决策{task}",
            payload=dict(
                unit=unit,
                writer=writer.request.task_id,
                revision=data.revision,
                mapping=digest([asdict(x) for x in items]),
            ),
        )
        job = Job(
            request,
            schema,
            _blocks(writer, key, data, task, items),
            replace(writer.receiver, role="W03"),
            "writer",
            writer.viewpoint,
            writer.cutoff,
            writer.moment,
            reviewer=writer.reviewer,
            scene=writer.scene,
            chapter=writer.chapter,
            budget=budget,
            profile=profile,
        )
        try:
            packet = gateway.prepare_target(job)
        except CompileError as exc:
            if str(exc) != "split_required":
                raise
            end = stop - 1
        else:
            accepted = (items, job, packet.frozen.fingerprint)
        stop = (len(accepted[0]) + end + 1) // 2
    return accepted


def freeze(gateway, review, lease, data: Inputs, *, budget=None, profile=None):
    """Use the reserved W01 execution slot. Never infer the decision from a W01 verdict."""
    check(
        review.schema.key == RoundKey("W01") and len(review.review_items) == 1,
        "single_review_required",
    )
    ((writer, packet),) = review.review_items
    preflight(writer, data)
    key = RoundKey("W03", "revision" if writer.schema.key.card == "V04" else "main")
    check(
        writer.request.expected == review.request.expected
        and writer.request.run_id == review.request.run_id
        and writer.reviewer == review.receiver
        and gateway.prepare_target(writer) == packet,
        "wrong_writer",
    )
    budget = budget or Budget()
    stamp = digest(
        [
            asdict(data),
            packet.frozen.fingerprint,
            review.request.fingerprint,
            budget.effective_limit,
            budget.service_limit,
        ]
    )
    service = gateway.service
    scope, (numbered, extra), prefix, task, old = service.db.read(
        lambda c: ledger.reserve(c, review, writer, data)
    )
    if old:
        check(stamp == old["inputs"], "changed_questions")
    ordered, skipped = select(writer, key, data, numbered, manifest=packet.compiled.manifest)
    items, decision, fp = _compile(
        gateway, writer, key, data, digest(scope), task, prefix, ordered, budget, profile
    )
    for x in ordered[len(items) :]:
        skipped[x.question_id] = (x.question_id, "超额未采用")
    batch = Batch(
        data.revision,
        prefix if items else None,
        items,
        decision,
        fp or packet.frozen.fingerprint,
        packet.frozen.fingerprint,
    )
    req = replace(
        review.request, payload=dict(inputs=stamp, unit=digest(scope), packet=batch.packet)
    )
    if old:
        check(
            old["packet"] == batch.packet and gateway.committer.lookup("question_freeze", req),
            "changed_questions",
        )
        if decision:
            service.db.read(lambda c: lookup(c, decision.request, batch.packet))
    else:
        gateway.committer.apply(
            "question_freeze",
            req,
            guard=service.guard(lease, req),
            write=lambda c, _: ledger.save(
                c, review, writer, batch, scope, stamp, numbered, extra, skipped
            ),
        )
    return batch
