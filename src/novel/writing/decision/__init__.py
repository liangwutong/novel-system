"""J02. Bind the sole W03 answer to the frozen slate. Only J03 may enact the choice."""

from dataclasses import dataclass, field
from typing import get_args

from novel.core.material import RecordRef, Request
from novel.core.material.model import check as require
from novel.gateway.dispatch import Job
from novel.gateway.schema import StrictModel
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing.questions import Batch, Item, lookup
from novel.writing.questions.protocol import ANSWERS, Example, Plan, Recall, Return, Write

ACTIONS = tuple(get_args(cls.model_fields["决定"].annotation)[0] for cls in ANSWERS)


@dataclass(frozen=True)
class Choice:
    request: Request
    unit: str
    revision: int
    writer: int
    item: Item | None = field(repr=False)
    value: StrictModel = field(repr=False)
    destination: str
    packet: str
    original: str

    @property
    def question_id(self):
        return self.item.question_id if self.item else None


def _references(blocks, items, target, citations):
    positions = sorted({p for item in items for p in item.evidence})
    sources = {}
    counts = {}
    for b in blocks:
        if b.slot in ("公开任务", "原句", "接缝", "回执"):
            n = counts[b.slot] = counts.get(b.slot, 0) + 1
            sources[f"{b.slot}{n}"] = b.text.splitlines()
    allowed = {f"原句{positions.index(i) + 1}" for i in target.evidence} if target else sources
    matched = False
    for cite in citations:
        name, quote = cite.材料别号, cite.引句
        lines = sources.get(name, ())
        if not (
            quote.strip()
            and name in allowed
            and 1 <= cite.段号 <= len(lines)
            and lines[cite.段号 - 1].count(quote) == 1
        ):
            return False
        matched |= target.focus in quote if target else name.startswith("公开任务")
    return matched


class Decision:
    def __init__(self, gateway, batch: Batch):
        job = batch.decision
        require(job and job.schema.key.card == "W03" and not job.tools, "missing_questions")
        self.gateway = gateway
        self.writing = gateway.writer_gateway or gateway
        self.job = job
        self.packet = gateway.prepare_target(job)
        self.original = batch.packet
        require(self.packet.frozen.fingerprint == self.original, "changed_decision")
        self.mapping = gateway.service.db.read(self._current)

    def _current(self, c):
        mapping = lookup(c, self.job.request, self.original)
        writer = graph.current(c, self.job.request.book_id, mapping.writer)
        require(
            writer["state"] == "blocked" and writer["reason"] == "writing_questions",
            "inactive_decision",
        )
        return mapping

    def resolve(self, value):
        """Validate business fields only after T03 has checked the exclusive branch."""
        revision = self.job.schema.key.mode == "revision"
        if type(value) is Write:
            return ("V04" if revision else "W04"), None
        require(type(value) in ANSWERS, "unknown_decision")
        alias = value.目标问题号
        items = self.mapping.items
        item = next((q for q in items if q.alias == alias), None)
        if alias == "本次任务":
            require(type(value) is Return, "invalid_whole_target")
        else:
            require(item and value.决定 in item.actions, "unauthorized_choice")
        if type(value) is Recall:
            require(
                (value.对象, value.旧事, value.用途) == (item.subject, item.focus, item.effect),
                "wrong_query",
            )
            return "W02", item
        if type(value) is Example:
            require(
                not revision
                and (value.原打算, value.可变处, value.阅读问题)
                == (item.effect, item.focus, item.question),
                "wrong_example",
            )
            return "L04", item
        if type(value) is Plan:
            require((value.设定, value.影响) == (item.focus, item.effect), "wrong_plan")
            return "P07", item
        require(
            type(value) is Return
            and _references(self.packet.compiled.manifest, items, item, value.依据),
            "wrong_evidence",
        )
        return ("V02" if revision else "P07"), item

    def check(self, value):
        try:
            self.resolve(value)
        except ValueError:
            return False
        return True

    def corrected(self):
        return self.writing.corrected(self.job, expected=self.original, check=self.check)

    def correction_review(self, request: Request, review: Job, *, profile=None, history=None):
        """The first W03 really was sent. Its authority does not extend to the B04 packet."""
        req = self.job.request

        def verify(c):
            self._current(c)
            row = c.execute(
                "SELECT reviewer,review_request FROM question_batches WHERE book_id=? AND request_id=?",
                (req.book_id, req.request_id),
            ).fetchone()
            require(
                row
                and tuple(row) == (review.request.task_id, review.request.request_id)
                and request.task_id != review.request.task_id
                and request.branch == req.branch,
                "wrong_correction_scope",
            )
            task = graph.current(c, req.book_id, req.task_id)
            require(task["reason"] == "repair_required", "unrepairable")

        self.gateway.service.db.read(verify)
        follow = self.corrected()
        first = self.packet.compiled
        if history is None:
            prior = review.blocks[6:] if review.blocks[6].reason else ()
            history = (
                *prior,
                Block(
                    "既发材料",
                    first.system + "\n" + first.user,
                    RecordRef(
                        request.book_id, "执笔原请求", self.job.request.task_id, self.job.attempt
                    ),
                    "private",
                    reason=self.original,
                ),
            )
        return self.gateway.approval.prepare(
            self.gateway,
            request,
            (follow,),
            limits=review.blocks[4],
            basis=review.blocks[5],
            history=history,
            profile=profile,
        )

    def resume(self):
        follow = self.corrected()
        packet = self.gateway.prepare_target(follow)
        req = follow.request

        def release(c):
            self._current(c)
            self.gateway.approval.require(follow, packet, connection=c)
            task = graph.current(c, req.book_id, req.task_id)
            if task["state"] == "blocked":
                require(task["reason"] == "repair_required", "unrepairable")
                graph.resume(c, req.book_id, req.task_id, "repair")

        self.gateway.service.db.write(release)

    def submit(self, lease, consumers, *, correction=False):
        """Each consumer is a local U05 writer. Nothing is dispatched by parsing alone."""
        require(
            set(consumers) == set(ACTIONS) and all(callable(v) for v in consumers.values()),
            "missing_consumer",
        )
        self.gateway.service.db.read(self._current)
        job = self.corrected() if correction else self.job
        expected = (
            self.gateway.prepare_target(job).frozen.fingerprint if correction else self.original
        )

        def accept(c, current, accepted, ref):
            mapping = self._current(c)
            value = accepted.value
            destination, item = self.resolve(value)
            choice = Choice(
                job.request,
                mapping.unit,
                mapping.revision,
                mapping.writer,
                item,
                value,
                destination,
                expected,
                self.original,
            )
            return consumers[value.决定](c, current, choice, ref)

        return self.writing.dispatch(job, lease, expected=expected, check=self.check, write=accept)
