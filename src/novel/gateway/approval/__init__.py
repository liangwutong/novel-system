"""W01. An approval exists only after the gateway commits the reviewed disclosure."""

import json
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING

from novel.core.material import RecordRef, Request
from novel.gateway.dispatch import DispatchError, Gateway, Job, _review_required, require
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block
from novel.prompts.compile.materials import visible
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow.lease import Lease, LeaseService

from .document import Verdicts, envelope, verified

if TYPE_CHECKING:
    from novel.gateway.profiles.registry import Profile


def _key(items):
    return RoundKey("W01", "main" if len(items) == 1 else "combined")


def _audience(target):
    if target.schema.key == RoundKey("W04", "trial"):
        require(target.request.branch, "missing_trial_branch")
        return "trial" + _digest(target.request.branch)[:16]
    # W03, W04, V04 and titles share writer-visible clues across all providers.
    # A private planner's evidence belongs only to that planning role.
    return target.schema.key.card if target.purpose in ("planning", "review") else ""


def _recipient(category):
    # The immutable W01 output records the role even when delivery is still unknown.
    # Existing public receipts use decision_digest; private ones use decision_card_digest.
    return category.rpartition("_")[0].partition("_")[2]


def _history(c, book, chapter, audience, exclude=None):
    # Conservatively count unresolved send intents as disclosed. Same-batch messages
    # were read together, so their use alone does not invalidate sibling approvals.
    rows = c.execute(
        """SELECT r.packet,json_extract(u.outputs,'$['||(r.position-1)||'][1]'),v.writer
           FROM send_reviews r JOIN receipts u USING(book_id,operation,request_id)
           JOIN task_calls t ON t.book_id=r.book_id AND t.task_id=r.target_task
                AND t.input_sha256=r.packet
           LEFT JOIN question_batches q ON q.book_id=t.book_id AND q.decision_task=t.task_id
           LEFT JOIN trial_selections v ON v.book_id=t.book_id AND v.writer=t.task_id
           WHERE r.book_id=? AND r.chapter=? AND t.state!='rejected'
             AND NOT EXISTS (SELECT 1 FROM send_reviews s
                 WHERE s.book_id=r.book_id AND s.request_id=? AND s.packet=r.packet)
           ORDER BY coalesce(q.writer,t.task_id),q.writer IS NULL,t.attempt""",
        (book, chapter, exclude),
    )
    history = {}
    for packet, category, writer in rows:
        recipient = _recipient(category)
        if recipient == audience or (audience.startswith("trial") and not recipient):
            history[packet] = None
        elif not audience and writer is not None and recipient.startswith("trial"):
            # Only the adopted draft becomes part of the public writer's history.
            # Reopen the signed D12 choice, never trust the mutable index alone.
            from novel.writing.select.evidence import chosen

            winning = chosen(c, book, writer)
            require(
                winning["calls"][0]["packet"] == packet
                and recipient == "trial" + _digest(winning["branch"])[:16],
                "changed_selection",
            )
            history[packet] = None
    return tuple(history)


def _digest(values):
    return sha256(canonical(values).encode()).hexdigest()


def _category(decision, ref, position, packet, history, audience):
    # Bind each mapping to the immutable receipt without exposing private evidence.
    label = decision + "_" + audience if audience else decision
    return label + "_" + _digest((ref, position, packet, history))


def _prior(job):
    return tuple(b.reason for b in job.blocks[6:] if b.reason)


def _empty(req):
    return Block(
        "既发材料",
        "本章此前无已发材料。",
        RecordRef(req.book_id, "审件", req.task_id, 5),
        "private",
    )


def record_verdict(
    c, req, ref, position, chapter, target_task, packet, history, decision, *, audience=""
):
    row = c.execute(
        """INSERT INTO send_reviews
        (book_id,request_id,review_ref,position,chapter,target_task,packet,history,decision)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            req.book_id,
            req.request_id,
            ref,
            position,
            chapter,
            target_task,
            packet,
            history,
            decision,
        ),
    )
    return RecordRef(
        req.book_id, _category(decision, ref, position, packet, history, audience), row.lastrowid, 1
    )


@dataclass(frozen=True, slots=True)
class Review:
    job: Job = field(repr=False)
    expected: str

    def _verdict(self):
        job = self.job
        req = job.request
        require(
            job.review_items and job.schema.key == _key(job.review_items), "missing_review_items"
        )

        def save(c, current, accepted, ref):
            # This callback runs only inside the guarded W01 dispatch transaction.
            outputs = []
            history = _digest(_prior(job))
            pairs = zip(job.review_items, accepted.value.条目, strict=True)
            for i, ((target, packet), verdict) in enumerate(pairs, 1):
                outputs.append(
                    record_verdict(
                        c,
                        req,
                        ref,
                        i,
                        job.chapter,
                        target.request.task_id,
                        packet.frozen.fingerprint,
                        history,
                        verdict.决定,
                        audience=_audience(target),
                    )
                )
            return Change(current, tuple(outputs))

        return save

    def submit(self, gateway: Gateway, lease: Lease):
        return gateway.dispatch(
            self.job,
            lease,
            expected=self.expected,
            check=lambda value: verified(self.job, value),
            write=self._verdict(),
        )

    def run(self, gateway: Gateway, claim, *, reread_length=False):
        """Run a scheduled review with T05 retry handling."""
        from novel.gateway.dispatch.structured import submit

        return submit(
            gateway,
            self.job,
            claim,
            reread_length=reread_length,
            expected=self.expected,
            check=lambda value: verified(self.job, value),
            write=self._verdict(),
        )


class Approvals:
    def __init__(self, service: LeaseService):
        self.service, self.db = service, service.db

    def prepare(
        self,
        gateway: Gateway,
        request: Request,
        targets: tuple[Job, ...],
        *,
        limits: Block,
        basis: Block,
        history: tuple[Block, ...] = (),
        step: int = 1,
        attempt: int = 1,
        profile: "Profile | None" = None,
    ) -> Review:
        """The reviewer's own job is a separate task. No writer is dispatched here."""
        require(gateway.approval is self and targets, "missing_review_items")
        items = tuple((target, gateway.prepare_target(target)) for target in targets)
        blocks = (*envelope(request, items), limits, basis, *(history or (_empty(request),)))
        first = targets[0]
        job = Job(
            request,
            ReplySchema(_key(items), Verdicts, route=gateway.route_for(_key(items), profile)),
            blocks,
            first.reviewer,
            "review",
            "审核",
            max(j.cutoff for j in targets),
            max(j.moment for j in targets),
            chapter=first.chapter,
            step=step,
            attempt=attempt,
            profile=profile,
            review_items=items,
        )
        self._validate(job)
        self.db.read(lambda c: self._current(c, job))
        return Review(job, gateway.prepare(job).frozen.fingerprint)

    def _validate(self, job):
        req, items = job.request, job.review_items
        require(
            items
            and job.schema.key == _key(items)
            and job.receiver
            and job.reviewer is None
            and job.purpose == "review"
            and not job.external
            and not job.tools
            and len({j.request.task_id for j, _ in items} | {req.task_id}) == len(items) + 1,
            "review_scope",
        )
        for item, _ in items:
            source = item.request
            if item.schema.key == RoundKey("W04", "trial"):
                require(
                    len(items) == 1
                    and source.branch
                    and (not req.branch or req.branch == source.branch),
                    "review_scope",
                )
            require(
                _review_required(item)
                and (len(items) == 1 or item.schema.key.card in ("W03", "W04", "V04"))
                and item.reviewer == job.receiver
                and req.book_id == source.book_id == self.service.book
                and req.run_id == source.run_id
                and req.expected == source.expected
                and item.chapter == job.chapter
                and item.cutoff <= job.cutoff
                and item.moment <= job.moment,
                "review_scope",
            )
        blocks = job.blocks
        require(
            len(blocks) >= 7
            and blocks[:4] == envelope(req, items)
            and blocks[4].slot == "限制"
            and blocks[5].slot == "私有依据"
            and blocks[5].scope == "private"
            and (
                blocks[6:] == (_empty(req),)
                or all(b.slot == "既发材料" and b.reason for b in blocks[6:])
            ),
            "review_materials",
        )
        require(
            visible(req, job.schema.key, blocks, job.purpose, job.cutoff, job.moment) == blocks
            and all(b.trim == "keep" for b in blocks),
            "review_visibility",
        )

    def _current(self, c, job):
        req = job.request
        audience = _audience(job.review_items[0][0])
        require(_history(c, req.book_id, job.chapter, audience) == _prior(job), "history_changed")
        for target, _ in job.review_items:
            row = c.execute(
                "SELECT run_id,snapshot_id,state FROM tasks WHERE book_id=? AND task_id=?",
                (req.book_id, target.request.task_id),
            ).fetchone()
            require(
                row
                and row["run_id"] == req.run_id
                and row["snapshot_id"] == req.expected.snapshot_id
                and row["state"] not in ("done", "stale"),
                "wrong_review_target",
            )

    def confirm_review(self, job, authority, *, committing=False, connection=None, prepare=None):
        if committing:
            self._current(connection, job)
            for target, packet in job.review_items:
                for item in (packet.original, packet):
                    if item is not None:
                        authority.confirm(
                            target.request, item.compiled, item.permissions, reviewer=job.receiver
                        )
            return
        try:
            self._validate(job)
            self.db.read(lambda c: self._current(c, job))
            for target, packet in job.review_items:
                require(prepare(target) == packet, "changed_review_item")
        except (ValueError, TypeError, AttributeError):
            raise DispatchError("invalid_review") from None

    def require(self, job, packet, *, connection=None):
        """Consult the most recent decision for this task, never a sibling or earlier approval."""
        return self.require_packet(
            job.request, job.chapter, packet.frozen.fingerprint, connection=connection
        )

    def require_packet(
        self, req, chapter, fingerprint, *, connection=None, history=None, review_request=None
    ):
        """The caller supplies the complete current exposure history for local handoffs."""

        def check(c):
            row = c.execute(
                """SELECT r.*,u.config_fingerprint,u.outputs,t.state FROM send_reviews r
                   JOIN receipts u USING(book_id,operation,request_id)
                   LEFT JOIN task_calls t ON t.book_id=r.book_id AND t.task_id=u.task_id
                          AND t.result_ref=r.review_ref
                   WHERE r.book_id=? AND r.target_task=? ORDER BY r.review_id DESC LIMIT 1""",
                (req.book_id, req.task_id),
            ).fetchone()
            require(
                row
                and row["state"] == "complete"
                and (review_request is None or row["request_id"] == review_request)
                and row["decision"] == "可发送"
                and not row["revoked"]
                and row["packet"] == fingerprint
                and row["chapter"] == chapter
                and row["config_fingerprint"] == self.service.runtime.scope.config_fingerprint,
                "missing_approval",
            )
            position = row["position"]
            outputs = json.loads(row["outputs"])
            require(position <= len(outputs), "wrong_approval_receipt")
            audience = _recipient(outputs[position - 1][1])
            category = _category(
                row["decision"],
                row["review_ref"],
                position,
                row["packet"],
                row["history"],
                audience,
            )
            require(
                outputs[position - 1] == [req.book_id, category, row["review_id"], 1],
                "wrong_approval_receipt",
            )
            current = (
                history
                if history is not None
                else _history(c, req.book_id, chapter, audience, row["request_id"])
            )
            require(_digest(current) == row["history"], "history_changed")

        return check(connection) if connection is not None else self.db.read(check)

    def revoke(self, fingerprint: str) -> int:
        return self.db.write(
            lambda c: (
                c.execute(
                    """UPDATE send_reviews SET revoked=1 WHERE book_id=? AND packet=?
               AND revoked=0 AND decision='可发送'""",
                    (self.service.book, fingerprint),
                ).rowcount
            )
        )
