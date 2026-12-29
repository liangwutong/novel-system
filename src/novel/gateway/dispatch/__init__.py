"""One approved packet, one physical attempt and one transactional handoff."""

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING

from novel.core.material import RecordRef, Request
from novel.core.rights import Action, Receiver
from novel.core.rights.policy import provider_retention
from novel.gateway.budget import BudgetError, Unaccepted, Wait, timeouts
from novel.gateway.probes import lookup as tool_probe
from novel.gateway.providers import Frozen, Wire, compile_request
from novel.gateway.providers.response import parse_response
from novel.gateway.schema import Repair, ReplyError, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, Budget, Compiled, External, compile_prompt
from novel.prompts.compile.model import Fit
from novel.prompts.registry import EXTENDED_EXTRACT
from novel.prompts.routes import primary
from novel.storage.commit import Committer, Receipt
from novel.workflow import graph
from novel.workflow.lease import Lease, LeaseService

from . import journal
from .authority import Authority

if TYPE_CHECKING:
    from novel.gateway.profiles.registry import Profile


class DispatchError(PermissionError):
    """Messages are safe to log. No source, headers or provider payload."""

    diagnostic: str | None = None


def require(ok, code):
    if not ok:
        raise DispatchError(code)


@dataclass(frozen=True, slots=True)
class Job:
    request: Request
    schema: ReplySchema
    blocks: tuple[Block, ...] = field(repr=False)
    receiver: Receiver
    purpose: str
    viewpoint: str
    cutoff: int
    moment: int
    reviewer: Receiver | None = None
    stream: bool = False
    scene: int = 0
    chapter: int = 0
    step: int = 1
    attempt: int = 1
    tools: tuple[str, ...] = ()
    addons: tuple[str, ...] = ()
    focus: str | None = None
    external: External | None = field(default=None, repr=False)
    budget: Budget = Budget()
    optional: bool = False
    profile: "Profile | None" = None
    review_items: tuple[tuple["Job", "Prepared"], ...] = field(default=(), repr=False)
    repair_of: int | None = None
    accept_until: datetime | None = None
    _selection: tuple[str, Fit | None] | None = field(default=None, repr=False, compare=False)

    def with_selection(self, offer: External, compiled: Compiled):
        """Carry counts, never discarded text or grants, through an identical recompile."""
        external = compiled.selected_external(offer)
        if external == offer:
            return replace(self, external=external)
        return replace(self, external=external, _selection=(compiled.fingerprint, compiled.fit))


@dataclass(frozen=True, slots=True)
class Prepared:
    compiled: Compiled = field(repr=False)
    wire: Wire
    frozen: Frozen
    permissions: tuple[str, ...]
    original: "Prepared | None" = field(default=None, repr=False)
    correction: Repair | None = field(default=None, repr=False, compare=False)
    reread_of: str | None = None

    def decode(self, job, reply, check):
        if self.correction:
            return self.correction.receive(reply, approved=self.compiled.fingerprint, check=check)
        return job.schema.receive(self.compiled, reply, check=check, budget=job.budget)


@dataclass(frozen=True, slots=True)
class Delivery:
    receipt: Receipt
    material: str
    fingerprint: str


_PLANNING_EXAMPLES = frozenset(
    (
        RoundKey("P01", "alternate"),
        RoundKey("P03", "alternate"),
        RoundKey("P05", "merge"),
        RoundKey("P07", "merge"),
    )
)


LENGTH_KEYS = (RoundKey("I01"), RoundKey("I02"), RoundKey("I04"))
REREAD_KEYS = (
    RoundKey("I01"),
    RoundKey("L01"),
    RoundKey("V01"),
    RoundKey("V01", "scene"),
    RoundKey("V01", "merge"),
)


def _book_outline(job):
    scope = job.request.payload.get("scope", {})
    previous = job.request.payload.get("previous")
    req = job.request
    if req.request_id in (f"volume_{req.task_id}", f"chapter_{req.task_id}"):
        level = req.request_id.partition("_")[0]
        card = "P03" if level == "volume" else "P07"
        return (
            job.purpose == "planning"
            and job.attempt == 1
            and req.run_id == "planning"
            and (level == "chapter" or req.expected.last_chapter == 0)
            and req.branch is None
            and not job.tools
            and not job.reviewer
            and not job.review_items
            and job.external is None
            and scope.get(level + "_index") is True
            and "doubt" not in scope
            and "read" not in scope
            and (
                (
                    job.schema.key == RoundKey(card)
                    and scope.get("mode") == "main"
                    and previous is None
                )
                or (
                    job.schema.key == RoundKey("P02", level)
                    and scope.get("mode") == level
                    and bool(previous)
                )
            )
        )
    return (
        job.purpose == "planning"
        and job.attempt == 1
        and not job.tools
        and not job.reviewer
        and not job.review_items
        and job.external is None
        and job.request.run_id == "planning"
        and job.request.request_id == f"book_{job.request.task_id}"
        and (
            job.schema.key == RoundKey("P01")
            and scope.get("mode") == "main"
            and previous is None
            or job.schema.key == RoundKey("P01", "replan")
            and scope.get("mode") == "replan"
            and bool(previous)
            and [b.scope for b in job.blocks if b.slot == "条件"]
            == ["proposal", "private", "proposal"]
            or job.schema.key == RoundKey("P02", "book")
            and scope.get("mode") == "book"
            and bool(previous)
            and "doubt" not in scope
            and "review_parent" not in scope
        )
    )


def _commission_review(job):
    req = job.request
    if not (
        req.run_id == "intake"
        and req.parent == 1
        and job.purpose == "summary"
        and job.attempt == 1
        and not job.reviewer
        and not job.review_items
        and job.external is None
    ):
        return False
    if job.schema.key == RoundKey("I03", "compare"):
        return (
            req.request_id == f"verify_{req.task_id}"
            and not req.payload.get("semantic")
            and req.payload.get("mode") == "compare"
            and not job.tools
        )
    return (
        job.schema.key == RoundKey("B03", "I03")
        and req.request_id.startswith("verify_read_")
        and bool(req.payload.get("paragraphs"))
        and job.tools in ((), ("回读原段",))
    )


def _compact_extraction(job):
    return (
        job.schema.key in (RoundKey("I01"), EXTENDED_EXTRACT)
        and job.request.run_id == "intake"
        and job.request.parent not in (None, 1)
        and "original" in job.request.payload
    )


def _trial_review(job):
    return (
        job.purpose == "review"
        and job.schema.key == RoundKey("W01")
        and len(job.review_items) == 1
        and (
            job.review_items[0][0].schema.key == RoundKey("W04", "trial")
            or (
                job.schema.key == RoundKey("W01")
                and job.request.run_id == "planning"
                and job.request.request_id == f"wa_{job.request.task_id}"
                and job.review_items[0][0].schema.key == RoundKey("P01", "alternate")
                and job.review_items[0][0].external is not None
                and job.review_items[0][0].request.parent == job.request.parent
                and job.review_items[0][0].request.book_id == job.request.book_id
            )
        )
    )


def _can_reread_length(job):
    if _trial_review(job):
        return True
    if _compact_extraction(job):
        return False
    return job.purpose == "summary" and (
        job.schema.key in LENGTH_KEYS or (job.schema.key.card == "B03" and _commission_review(job))
    )


def can_reread(job):
    if _compact_extraction(job):
        return False
    if _book_outline(job) or _commission_review(job):
        return True
    if job.schema.key == RoundKey("I03", "compare"):
        # The I04 interpretation audit has its own frozen data shape.
        return (
            job.request.run_id == "intake"
            and job.request.request_id == f"intent_{job.request.task_id}"
            and bool(job.request.payload.get("previous"))
            and not job.request.payload.get("indexed")
        )
    # Only a short-form rewrite carries both the allowlist and a frozen private reading.
    return job.schema.key in REREAD_KEYS or (
        job.schema.key == RoundKey("I04")
        and bool(job.request.payload.get("previous"))
        and sum(b.slot == "公开范围" for b in job.blocks) == 2
    )


def _review_required(job):
    # Only a fixed, synthetic message can use a probe grant.
    if job.request.book_id.startswith("FlashFormat_"):
        from novel.gateway.probes import repair

        require(repair.matches(job), "format_scope")
        return False
    key = job.schema.key
    if key == tool_probe.KEY:
        require(tool_probe.matches(job), "tool_scope")
        return False
    annotating = key in (
        RoundKey("L01"),
        RoundKey("L02"),
        RoundKey("L02", "merge"),
        RoundKey("L03", "initial"),
        RoundKey("L03", "verify"),
    )
    expanding = key in (RoundKey("B03", "L02"), RoundKey("B03", "L03"))
    annotation = job.request.book_id.startswith("annotation_")
    if annotation and job.purpose == "probe":
        # L01, L03 and L02 each need a book-local mode proof. The fixed payload and
        # schema still pass through the shared synthetic check below.
        from novel.gateway.profiles.story import matches

        require(
            (key in (RoundKey("W01"), RoundKey("P07")) or matches(job))
            and job.profile is not None
            and job.profile.route == primary(key)
            and job.receiver.role == key.card
            and not job.stream
            and all(
                b.trim == "keep" and type(b.source) is RecordRef and b.source.category == "自拟"
                for b in job.blocks
            ),
            "annotation_scope",
        )
    else:
        require(annotation == (annotating or expanding), "annotation_scope")
    if job.purpose != "probe":
        reading = key.card == "L06" and key.mode in ("batch", "merge", "stop", "contrast")
        lookup = reading or key in (RoundKey("L05", "gather"), RoundKey("L05", "select"))
        anonymous = job.request.book_id.startswith("learning_")
        require(anonymous == lookup, "learning_scope")
        if lookup:
            alias = job.request.book_id.removeprefix("learning_")
            require(
                len(alias) == 32
                and all(c in "0123456789abcdef" for c in alias)
                and job.purpose == "summary"
                and (key.mode == "gather" or not job.tools)
                and (not reading or (job.external and job.external.selections))
                and (job.external is None or job.external.use.mode is Action.DISPLAY),
                "learning_scope",
            )
            return False
    if (
        expanding
        and job.purpose == "summary"
        and job.tools in ((), ("扩读原作",))
        and job.external is None
    ):
        return False
    if (
        key in (RoundKey("W02"), RoundKey("W02", "review"))
        and job.purpose == "summary"
        and job.external is None
        and job.tools in ((), ("查本书",), ("回读原段",), ("查本书", "回读原段"))
    ):
        return False
    if job.purpose == "probe":
        from novel.gateway.profiles.probes import synthetic

        require(synthetic(job), "invalid_probe")
        return False
    if (
        key in (RoundKey("B03", "I04"), RoundKey("B03", "I03"))
        and job.purpose == "summary"
        and job.tools in ((), ("回读原段",))
        and job.external is None
    ):
        return False
    if key in (
        RoundKey("F02"),
        RoundKey("F02", "batch"),
        RoundKey("F02", "merge"),
        RoundKey("B03", "F02"),
    ):
        require(
            job.purpose == "planning"
            and not job.stream
            and job.external is None
            and bool(job.tools) == (key.card == "B03")
            and set(job.tools) <= {"查本书", "回读原段"},
            "handoff_scope",
        )
        return False
    if key in (RoundKey("F01"), RoundKey("P02", "replacement"), RoundKey("B03", "F01")):
        require(
            job.purpose == "planning"
            and not job.stream
            and job.external is None
            and (not job.tools or key.card == "B03" and set(job.tools) <= {"查本书", "回读原段"}),
            "replan_scope",
        )
        return False
    if key in (RoundKey("P08", "trial"), RoundKey("V01", "merge"), RoundKey("V02", "trial")):
        purpose = {"P08": "planning", "V01": "summary", "V02": "review"}[key.card]
        require(
            job.purpose == purpose and not job.tools and not job.stream and job.external is None,
            "manuscript_scope",
        )
        return False
    if (
        key
        in (
            RoundKey("I01"),
            EXTENDED_EXTRACT,
            RoundKey("V01"),
            RoundKey("V01", "scene"),
            RoundKey("I02"),
            RoundKey("I04"),
            RoundKey("I04", "batch"),
            RoundKey("I04", "merge"),
            RoundKey("I03", "independent"),
            RoundKey("I03", "projection", 2),
            RoundKey("I03", "compare"),
        )
        and job.purpose == "summary"
        and not job.tools
        and job.external is None
    ):
        if key == EXTENDED_EXTRACT:
            batch = job.request.payload.get("batch")
            require(
                _compact_extraction(job)
                and job.request.request_id == f"I01_{job.request.task_id}"
                and (batch == job.step or (job.attempt == 2 and batch == job.step - 1)),
                "extraction_scope",
            )
        return False
    if (
        key
        in (
            RoundKey("L04"),
            RoundKey("P01"),
            RoundKey("P01", "merge"),
            RoundKey("P01", "replan"),
            RoundKey("P02", "book"),
            RoundKey("P02", "volume"),
            RoundKey("P02", "closing"),
            RoundKey("P02", "chapter"),
            RoundKey("P02", "pair", 2),
            RoundKey("P07"),
            RoundKey("P07", "compare"),
            RoundKey("A01"),
            RoundKey("A02"),
            RoundKey("P07", "trial", 2),
            RoundKey("P08"),
            RoundKey("F03"),
            RoundKey("P03"),
            RoundKey("P03", "rolling"),
            RoundKey("P03", "replan"),
            RoundKey("P04"),
            RoundKey("P05"),
            RoundKey("P06"),
            RoundKey("P09"),
        )
        and job.purpose == "planning"
        and not job.tools
        and job.external is None
    ):
        return False
    if (
        key.card == "B03"
        and key.mode in ("P01", "P03", "P05", "P07")
        and job.purpose == "planning"
        and job.tools
        and job.external is None
    ):
        # T01 defines admissible actions. T02 checks this exact enabled subset.
        return False
    comparing = key in (RoundKey("L07"), RoundKey("L07", "plan"), RoundKey("L07", "book"))
    if not job.tools and (
        (annotating and job.purpose == "summary") or (comparing and job.purpose == "review")
    ):
        external = job.external
        require(
            external
            and external.use.mode is (Action.ANNOTATE if annotating else Action.COMPARE)
            and external.selections
            and len({s.grant.fingerprint for s in external.selections}) == 1,
            "annotation_scope" if annotating else "comparison_scope",
        )
        return False
    if key.card == "B03" and key.mode in ("V03", "V06"):
        require(
            job.purpose == "review"
            and not job.stream
            and job.external is None
            and job.tools
            and set(job.tools) <= {"查本书", "回读原段"},
            "review_scope",
        )
        return False
    if key in (RoundKey("W06"), RoundKey("W05", "revision"), RoundKey("W05", "trial")):
        require(
            job.purpose == "review" and not job.tools and not job.stream and job.external is None,
            "review_scope",
        )
        return True
    if key in (
        RoundKey("V03"),
        RoundKey("V06"),
        RoundKey("V06", "review"),
        RoundKey("V02", "independent"),
        RoundKey("V02", "compare"),
        RoundKey("F04"),
        RoundKey("F05"),
    ):
        require(
            job.purpose == "review" and not job.tools and not job.stream and job.external is None,
            "review_scope",
        )
        return False
    if key.card == "W01" and job.purpose == "review":
        return False
    if (
        key in (RoundKey("V05", "volume"), RoundKey("V05", "chapter"))
        and job.purpose == "writer"
        and not job.tools
        and job.external is None
    ):
        return True
    if key in _PLANNING_EXAMPLES and job.purpose == "planning":
        require(
            not job.tools
            and not job.stream
            and (job.external is None or job.external.use.mode is Action.EXAMPLE),
            "example_scope",
        )
        return True
    if key.card in ("W03", "V04") and job.purpose == "writer":
        require(
            not job.tools and job.external is None and (key.card != "W03" or not job.stream),
            "writer_scope",
        )
        return True
    if key.card == "W04" and job.purpose == "writer":
        require(
            not job.tools and (job.external is None or job.external.use.mode is Action.EXAMPLE),
            "writer_scope",
        )
        return True
    raise DispatchError("unwired_round")


def _resolution(status):
    if status in ("interrupted", "truncated"):
        return {"complete": False}
    if status == "accepted":
        return {}
    when = {
        "permission_unavailable": "permission",
        "revoked": "permission",
        "repair_required": "repair",
        "missing_usage": "reconcile",
        "invalid_usage": "reconcile",
    }
    return {"block": (status, when.get(status, "rebuild"))}


class Gateway:
    def __init__(
        self,
        config,
        service: LeaseService,
        authority: Authority,
        transport,
        budget_fen: int,
        *,
        approval=None,
        accounting=None,
        registry=None,
        writer_gateway=None,
    ):
        scope = service.runtime.scope
        require(config.subject == scope.subject + ":gateway", "wrong_scope")
        if registry is not None:
            from novel.gateway.profiles.registry import Registry

            require(type(registry) is Registry and registry.service is service, "registry_scope")
        self.registry = registry
        if config.replay:
            require(scope.space == "replay", "wrong_scope")
        else:
            from novel.gateway.profiles.live import LiveTransport

            require(
                scope.space in ("live", "production")
                and type(transport) is LiveTransport
                and registry is not None
                and accounting is not None,
                "wrong_scope",
            )
            require(
                accounting.ledger.runtime is service.runtime
                and accounting.lookup is None
                and accounting.policies == (transport.grant.policy,),
                "accounting_scope",
            )
            transport.require_scope(config, service)
            budget_fen = min(budget_fen, transport.grant.budget_fen)
        self.config, self.service, self.authority = config, service, authority
        if approval is not None:
            from novel.gateway.approval import Approvals

            require(type(approval) is Approvals and approval.service is service, "approval_scope")
        if writer_gateway is not None:
            require(
                writer_gateway.service is service
                and writer_gateway.config == config
                and writer_gateway.authority is authority
                and writer_gateway.registry is registry
                and approval is not None
                and writer_gateway.approval is approval,
                "writer_scope",
            )
        self.writer_gateway = writer_gateway
        self.approval = approval
        self.accounting = accounting
        self._transport = transport
        submission = service.db.read(
            lambda c: c.execute(
                "SELECT budget_fen FROM submissions WHERE book_id=?", (service.book,)
            ).fetchone()
        )
        self.project_fen = budget_fen
        self.budget = min(budget_fen, submission[0]) if submission else budget_fen
        self.committer = Committer(service.db, service.runtime)

    def accepts_account(self, profile):
        try:
            return self.accounting.policy_for(profile.route).account == profile.account
        except BudgetError:
            # Missing or ambiguous rates invalidate a binding before any reservation.
            return False

    def billing(self, key, profile):
        """Read only the accounting context that would dispatch this role."""
        self.route_for(key, profile)
        return self.accounting, self.budget

    def route_for(self, key, profile):
        if profile is None:
            require(self.registry is None, "missing_profile")
            return primary(key)
        from novel.gateway.profiles.registry import Profile

        require(
            self.registry and type(profile) is Profile and profile.key == key, "missing_profile"
        )
        self.registry._scope(profile)
        return profile.route

    def prepare_target(self, job: Job) -> Prepared:
        """Freeze with the target's actual profile and budget, independently of the reviewer."""
        require(_review_required(job), "review_scope")
        if job.purpose == "review":
            return self.prepare(job)
        return (self.writer_gateway or self).prepare(job)

    def prepare(self, job: Job) -> Prepared:
        if job.repair_of is not None:
            # W01 must see the actual B04 bytes, including the previously delivered answer.
            require(
                job.schema.key.card == "W03" and 0 < job.repair_of < job.attempt and job.step > 1,
                "repair_scope",
            )
            source = replace(job, step=job.step - 1, attempt=job.repair_of, repair_of=None)
            follow, packet = self._correction(source, None, lambda _: True, reviewed=True)
            require(follow.attempt == job.attempt, "attempt_changed")
            return packet
        req = job.request
        require(req.book_id == self.service.book and job.purpose in self.config.purposes, "scope")
        if job.schema.key == RoundKey("W05", "trial"):
            require(self.config.replay, "trial_selection_replay_only")
        review = _review_required(job)
        require(not job.review_items or job.schema.key.card == "W01", "review_item_scope")
        require(review == (job.reviewer is not None), "approval_scope")
        if review:
            require(
                "review" in self.config.purposes
                and any(ep.provider == job.reviewer.provider for ep in self.config.endpoints),
                "review_endpoint",
            )
        if job.external:
            require(job.external.reader is self.authority.reader, "reader_scope")
        key = job.schema.key
        route = self.route_for(key, job.profile)
        require(job.schema.route == route, "schema_route")
        if review and not self.registry:
            require(job.reviewer.provider == primary(RoundKey("W01")).provider, "review_endpoint")
        if key == tool_probe.KEY:
            return self._seal(job, tool_probe.compile_turn(self.service, job), False)
        if req.book_id.startswith("FlashSeam_") and job.purpose == "probe":
            from novel.gateway.probes import seam

            if key == seam.CUT:
                return self._seal(job, seam.cut_packet(), False)
            if req.request_id in seam.RESUMES:
                seam.retained(self.service, req.payload["first"])
                if req.request_id == "resume2":
                    seam.failed_resume(self.service)
        if req.book_id.startswith("FlashFormat_"):
            from novel.gateway.probes import repair

            fix = repair.correction(job)
            return self._seal(job, fix.prompt, False, correction=fix)
        compiled = compile_prompt(
            req,
            key,
            job.blocks,
            receiver=job.receiver,
            purpose=job.purpose,
            cutoff=job.cutoff,
            moment=job.moment,
            external=job.external,
            addons=job.addons,
            focus=job.focus,
            tools=job.tools,
            budget=job.budget,
            output_format=job.schema.output_format,
            route=route,
            reviewer_provider=job.reviewer.provider if review else None,
        )
        if (
            job._selection
            and type(job._selection[1]) is Fit
            and compiled.fingerprint == job._selection[0]
        ):
            compiled = replace(compiled, fit=job._selection[1])
        return self._seal(job, compiled, review)

    def _wire(self, job, compiled):
        if job.schema.key == tool_probe.KEY:
            return tool_probe.wire(self.config, job, compiled)
        return compile_request(self.config, compiled, stream=job.stream)

    def _seal(self, job, compiled, review, *, original=None, correction=None, reread_of=None):
        req, key = job.request, job.schema.key
        if not self.config.replay and (
            compiled.reading is not None
            or (original is not None and original.compiled.reading is not None)
            or any(
                p.compiled.reading is not None
                or (p.original is not None and p.original.compiled.reading is not None)
                for _, p in job.review_items
            )
        ):
            # DeepSeek builds a disk cache even on misses. A self-authored
            # probe profile is not an external-work retention declaration.
            for receiver in (compiled.receiver, job.reviewer):
                if receiver is not None and receiver.provider == "deepseek":
                    if receiver.retention_seconds is None:
                        readings = [compiled.reading]
                        if original is not None:
                            readings.append(original.compiled.reading)
                        for _, reviewed in job.review_items:
                            readings.append(reviewed.compiled.reading)
                            if reviewed.original is not None:
                                readings.append(reviewed.original.compiled.reading)
                        # W01 may see several independently authorised original spans.
                        require(
                            all(
                                reading.selections
                                and all(
                                    provider_retention(
                                        item.grant, reading.use, item.bounds, receiver
                                    )
                                    for item in reading.selections
                                )
                                for reading in readings
                                if reading is not None
                            ),
                            "external_retention",
                        )
                    else:
                        require(
                            receiver.cache and receiver.retention_seconds > 0, "external_retention"
                        )
        permissions = self.authority.check(req, compiled, reviewer=job.reviewer)
        wire = self._wire(job, compiled)
        locator = dict(
            schema=1,
            **asdict(key),
            parent=req.parent or "root",
            chapter=job.chapter,
            scene=job.scene,
            branch=req.branch or "main",
            step=job.step,
            attempt=job.attempt,
        )
        context = dict(
            scope=self.service.runtime.scope.space,
            snapshot=asdict(req.expected),
            materials=[asdict(b) for b in compiled.manifest],
            permission=permissions,
            prerequisites=req.fingerprint,
            budget=self.budget,
            retry=job.attempt - 1,
            purpose=job.purpose,
            receiver=asdict(job.receiver),
            reviewer=asdict(job.reviewer) if review else None,
            viewpoint=job.viewpoint,
            template=compiled.template.digest,
            cutoff=job.cutoff,
            moment=job.moment,
            tools=compiled.tools,
            contract=sha256(compiled.output_format.encode()).hexdigest(),
            url=wire.url,
            compiled=compiled.fingerprint,
        )
        if self.project_fen != self.budget:
            # Equal ceilings are already bound by budget. Do not sign the fluctuating balance.
            context["project_fen"] = self.project_fen
        if reread_of:
            context["reread_of"] = reread_of
        if original:
            context["correction_of"] = original.frozen.fingerprint
        if job.review_items:
            context["review_items"] = [item.frozen.fingerprint for _, item in job.review_items]
        if job.profile is not None:
            profile = job.profile
            require(
                any(
                    (e.provider, e.base_url, e.credential_ref)
                    == (wire.route.provider, profile.endpoint, profile.credential_ref)
                    for e in self.config.endpoints
                ),
                "profile_endpoint",
            )
            if self.accounting:
                require(
                    profile.route == wire.route and self.accepts_account(profile), "profile_account"
                )
            context["profile"] = profile.fingerprint
        packet = Prepared(
            compiled,
            wire,
            wire.freeze(locator, context),
            permissions,
            original,
            correction,
            reread_of,
        )
        if self.registry:
            self.registry.validate(job.profile, packet)
        return packet

    def _recheck(self, job, packet):
        for item in (packet.original, packet):
            if item is not None:
                permissions = self.authority.check(
                    job.request, item.compiled, reviewer=job.reviewer
                )
                require(permissions == item.permissions, "permission_changed")
        self._approval(job, packet)

    def _approval(self, job, packet, connection=None):
        if self.registry:
            # An original's chapter is a source coordinate. Its annotation DB has no locked chapters.
            # Isolated trials can start at a mid-book seam. The source chapter
            # is still checked against the trial task and its exact W01 approval.
            trial = RoundKey("W04", "trial")
            target = (
                job.review_items[0][0]
                if job.schema.key == RoundKey("W01") and len(job.review_items) == 1
                else job
            )
            isolated = (
                target.schema.key == trial
                and target.request.run_id == job.request.run_id == "R03"
                and target.request.book_id == job.request.book_id
                and target.request.branch == "trial"
                and target.external is None
                and target.purpose == "writer"
                and not target.tools
            )
            if (
                target.schema.key == trial
                and target.purpose != "probe"
                and target.profile
                and target.profile.isolated_trial
                and target.profile.plan == "deepseek"
            ):
                from novel.gateway.profiles.registry import voice_book

                if voice_book(self.service.book):
                    # Dedicated trial books have no locked content. The task,
                    # not a hard-coded run name, fixes the source chapter.
                    req = target.request

                    def trial_task(c):
                        row = graph.current(c, self.service.book, req.task_id)
                        return (
                            row["kind"] == "trial"
                            and row["chapter"] == target.chapter
                            and row["run_id"] == req.run_id == job.request.run_id
                            and row["snapshot_id"] == req.expected.snapshot_id
                            and graph.head(c, self.service.book) == req.expected
                        )

                    require(
                        req.book_id == job.request.book_id == self.service.book
                        and req.branch
                        and target.purpose == "writer"
                        and target.profile.variant == (target.external is not None)
                        and (
                            trial_task(connection)
                            if connection is not None
                            else self.service.db.read(trial_task)
                        ),
                        "trial_scope",
                    )
                    isolated = True
            boundary = (
                0
                if job.request.book_id.startswith(("annotation_", "learning_"))
                or (isolated and target.profile is not None and target.profile.isolated_trial)
                else job.chapter
            )
            handoff = job.schema.key.card == "F02"
            if (handoff or job.schema.key == RoundKey("F05")) and job.purpose != "probe":
                # Both volume and final reviews read the last lock under the
                # current binding. Keep the actual source chapter on the wire.
                req = job.request
                snapshot = req.expected

                def current(c):
                    return graph.head(c, req.book_id)

                require(
                    job.purpose == ("planning" if handoff else "review")
                    and req.run_id == "planning"
                    and req.book_id == self.service.book == snapshot.book_id
                    and job.chapter == job.cutoff == snapshot.last_chapter > 0
                    and req.branch is None
                    and job.external is None
                    and snapshot
                    == (
                        current(connection)
                        if connection is not None
                        else self.service.db.read(current)
                    ),
                    "handoff_snapshot" if handoff else "terminal_snapshot",
                )
                boundary = snapshot.last_chapter + 1
            self.registry.require(job.profile, boundary, connection=connection)
        if not self.config.replay:
            self._transport.authorize(job.profile)
        if _review_required(job):
            require(self.approval is not None, "missing_approval")
            self.approval.require(job, packet, connection=connection)
        elif job.review_items:
            require(self.approval is not None, "missing_review")
            self.approval.confirm_review(
                job,
                self.authority,
                committing=connection is not None,
                connection=connection,
                prepare=None if connection is not None else self.prepare_target,
            )

    def _send(self, job, lease, packet, prior):
        service = self.service
        clock = service.runtime.clock
        wire = packet.wire
        frozen = packet.frozen
        duration = timeouts(wire.key).total
        if job.accept_until is not None:
            require(job.optional and job.accept_until > clock.utc_now(), "expired")
        meter = self.accounting
        supersede = None
        if prior and prior.state == "unknown":
            require(
                meter and meter.replace_unknown and clock.utc_now() >= prior.deadline,
                "reconcile_required",
            )
            old_job = replace(job, attempt=prior.attempt)
            old = self.prepare(old_job)
            if packet.reread_of:
                require(
                    job.schema.key == RoundKey("I03", "compare") and job.attempt == 3,
                    "recovery_scope",
                )
                old = self._seal(old_job, old.compiled, False, reread_of=packet.reread_of)
            require(prior.input_sha256 == old.frozen.fingerprint, "changed_call")
            require(journal.load(service.db, prior) is None, "recover_original")
            if meter.lookup is not None:
                require(meter.lookup(prior) is None, "recover_original")
            meter.ledger.unknown(meter.request(old_job, old, self.budget))
            supersede = prior
        if meter:
            task = service.db.read(lambda c: graph.current(c, service.book, lease.task_id))
            require(bool(task["optional"]) == job.optional, "optional_scope")
            reservation = meter.admit(
                job,
                packet,
                self.budget,
                service.runtime,
                supersede=supersede is not None,
                no_intent=True,
                project_fen=self.project_fen,
            )
        call = None
        try:
            deadline = clock.utc_now() + timedelta(seconds=duration)
            if job.accept_until is not None:
                deadline = min(deadline, job.accept_until)
            call = service.begin(
                lease,
                frozen.fingerprint,
                frozen.fingerprint,
                reservation.call_id if meter else "replay",
                deadline,
                supersede=supersede,
            )
            require(call.attempt == job.attempt, "attempt_changed")
            self._recheck(job, packet)
            wire.verify_body(self._wire(job, packet.compiled).body)
            # begin() may yield after it persists the intent. A still-valid lease
            # can outlive the exact book snapshot used to freeze this packet.
            live = service.guard(lease, job.request)

            def before_send(c):
                require(live(c), "expired")
                require(graph.head(c, service.book) == job.request.expected, "stale")

            service.db.read(before_send)
            require(clock.utc_now() < call.deadline, "expired")
        except Exception:
            # No transport has been entered. Do not use this branch after a send.
            if meter:
                meter.ledger.reject(reservation, "not_sent", lease.key)
            if call is not None:
                service.reject(lease, call)
            raise
        start = clock.monotonic_ns()
        try:
            if self.config.replay:
                frames = self._transport(frozen.data, fingerprint=frozen.fingerprint, verified=True)
            else:
                frames = self._transport.send(job.profile, wire, call.deadline)
            service.sent(lease, call)
            result = parse_response(
                wire.route, frames, stream=wire.stream, elapsed_ns=clock.monotonic_ns() - start
            )
        except Unaccepted as exc:
            if not meter:
                raise
            delay = meter.ledger.reject(
                reservation, exc.reason, lease.key, retry_after=exc.retry_after
            )
            service.reject(lease, call)
            if delay is None:
                raise BudgetError(exc.reason) from None
            raise Wait(exc.reason, delay) from None
        except Exception:
            if meter:
                meter.ledger.unknown(reservation)
            raise
        return call, result

    def _receive(self, job, lease, packet, call, result, check, *, recovered=False):
        service = self.service
        material = packet.compiled.fingerprint
        status = result.status
        accepted = None
        diagnostic = None
        if job.accept_until and service.runtime.clock.utc_now() >= job.accept_until:
            # A late optional branch still settles its usage but has no retrievable text.
            status = "expired"
        try:
            self._recheck(job, packet)
            if job.schema.key == tool_probe.KEY and status in ("unexpected_tool", "ok"):
                try:
                    accepted = tool_probe.decode(job, packet, result)
                    status = "accepted"
                except ValueError:
                    status = tool_probe.failure(result)
            elif status == "ok":
                accepted = packet.decode(job, result.reply, check)
                status = "accepted"
                if isinstance(accepted, Repair):
                    final = packet.reread_of or (
                        job.schema.key != EXTENDED_EXTRACT and _compact_extraction(job)
                    )
                    status = "schema_error" if final else "repair_required"
        except ReplyError as exc:
            # Only this closed set of generated object probes needs a more precise
            # failure code. Never expose the response or parser diagnostics in logs.
            if job.purpose == "probe" and service.book.startswith("FlashObject_"):
                status = "probe_" + exc.code
            else:
                status = "schema_error"
                # Return only a known category to the caller. No response is retained.
                if exc.code in {
                    "semantic_rejection",
                    "review_count",
                    "review_scope",
                    "review_reason",
                    "review_source",
                    "review_quote",
                    "review_slot",
                    "prose_empty",
                    "prose_label",
                    "prose_object",
                    "invalid_json",
                    "extra_field",
                    "missing_field",
                    "invalid_fields",
                    "invalid_choice",
                    "duplicate_key",
                    "object_required",
                    "invalid_placeholder",
                    "coercion",
                }:
                    diagnostic = exc.code
        except PermissionError as exc:
            status = (
                "permission_unavailable" if exc.args == ("permission_unavailable",) else "revoked"
            )
        if self.registry and result.status == "wrong_model":
            self.registry.invalidate(job.profile, "drift")
        success = status == "accepted"
        ref = journal.store(
            service.db,
            call,
            packet.wire.key,
            material,
            result,
            status=status,
            packet=packet,
            recovered=recovered,
            retain=status in ("accepted", "interrupted", "truncated", "repair_required")
            or (
                status.startswith("probe_")
                and job.purpose == "probe"
                and service.book.startswith("FlashObject_")
            ),
        )
        meter = self.accounting
        if meter:
            meter.ledger.settle(meter.request(job, packet, self.budget), result.usage)
        receive = service.reconcile if recovered else service.receive
        require(receive(lease, call, ref, **_resolution(status)), "late_reply")
        if not success:
            error = DispatchError(status)
            error.diagnostic = diagnostic
            raise error
        return accepted, ref

    def _restore(self, job, lease, packet, call, check):
        require(call.input_sha256 == packet.frozen.fingerprint, "changed_call")
        saved = journal.load(self.service.db, call)
        meter = self.accounting
        if saved is None and call.state == "unknown" and meter:
            rejected = meter.ledger.rejection(meter.request(job, packet, self.budget))
            if rejected:
                self.service.reject(lease, call)
                raise BudgetError(rejected)
            require(meter.lookup is not None, "reconcile_required")
            result = meter.lookup(call)
            require(result and result.model == packet.wire.route.model, "reconcile_required")
            return self._receive(job, lease, packet, call, result, check, recovered=True)
        require(
            saved
            and saved.key == job.schema.key
            and saved.fingerprint == packet.compiled.fingerprint,
            "reconcile_required",
        )
        if meter:
            meter.ledger.settle(meter.request(job, packet, self.budget), saved.result.usage)
        if saved.status != "accepted":
            if call.state == "unknown":
                self.service.reconcile(lease, call, saved.result_ref, **_resolution(saved.status))
            raise DispatchError(saved.status)
        accepted = (
            tool_probe.decode(job, packet, saved.result)
            if job.schema.key == tool_probe.KEY
            else packet.decode(job, saved.result.reply, check)
        )
        require(not isinstance(accepted, Repair), "repair_required")
        if call.state == "unknown":
            require(self.service.reconcile(lease, call, saved.result_ref), "reconcile_required")
        else:
            require(call.state == "complete" and call.result_ref == saved.result_ref, "unresolved")
        return accepted, saved.result_ref

    def dispatch(self, job: Job, lease: Lease, *, expected: str, check, write) -> Delivery:
        """Check is pure. Write consumes one validated result inside the fenced U05 transaction."""
        return self._dispatch(job, lease, self.prepare(job), expected, check, write)

    def _followup(self, job, expected, status, *, reviewed=False):
        require(
            job.repair_of is None and job.purpose != "probe" and _review_required(job) == reviewed,
            "repair_scope",
        )
        original = self.prepare(job)
        if reviewed:
            # A new W01 decision supersedes the old one. Check the original's
            # immutable send receipt here and the new decision on every actual send.
            require(job.schema.key.card == "W03" and status == "repair_required", "repair_scope")
            if expected is None:
                expected = original.frozen.fingerprint
        else:
            self._recheck(job, original)
        require(original.frozen.fingerprint == expected, "request_changed")
        first = self.service.attempt(job.request.task_id, job.attempt)
        require(
            first and first.state == "complete" and first.input_sha256 == expected, "repair_source"
        )
        saved = journal.load(self.service.db, first)
        require(
            saved
            and saved.status == status
            and saved.key == job.schema.key
            and saved.fingerprint == original.compiled.fingerprint,
            "repair_source",
        )
        latest = self.service.latest(job.request.task_id)
        number = max(job.attempt + 1, latest.attempt + int(latest.state == "rejected"))
        follow = replace(job, attempt=number, step=job.step + 1)
        return original, saved, follow

    def verify_trial_stops(self, job, expected):
        """Rebuild both failed review packets without issuing another call."""
        require(_trial_review(job) and job.request.branch == "edition", "reread_scope")
        last = self.service.latest(job.request.task_id)
        require(
            last and last.attempt == 2 and last.state in ("fragment", "complete"), "reread_source"
        )
        follow, packet = self._reread_packet(job, expected, length=True, resolution=False)
        require(last.input_sha256 == packet.frozen.fingerprint, "request_changed")
        self._length_receipt(follow, packet, journal.load(self.service.db, last))

    def finish_length(self, job, expected, claim):
        """Reconcile a metered stop as a failed payload. No new send, no selection."""
        service, task = self.service, job.request.task_id
        # A compact job may be reconciled locally before an explicit mode change.
        # It still cannot re-read or re-send the same packet.
        require(
            _can_reread_length(job)
            or (job.schema.key == RoundKey("I01") and _compact_extraction(job)),
            "reread_scope",
        )
        base = self.prepare(job)
        require(base.frozen.fingerprint == expected and job.attempt == 1, "request_changed")
        first = service.attempt(task, 1)
        require(
            first and first.state in ("fragment", "complete") and first.input_sha256 == expected,
            "reread_source",
        )
        saved = journal.load(service.db, first)
        self._length_receipt(job, base, saved)
        if first.state == "fragment":
            self._recheck(job, base)
            lease = claim(task)
            require(
                service.reconcile(lease, first, saved.result_ref, block=("truncated", "rebuild")),
                "reconcile_required",
            )

    def finish_resolution_pair(self, job, expected, claim, *, recompose=False, isolate=False):
        """Check both spent packets before partitioning or re-indexing rejected evidence."""
        resolution = job.schema.key == RoundKey("I02")
        intent = (
            not recompose
            and not isolate
            and job.schema.key == RoundKey("I04")
            and job.step == 1
            and job.request.run_id == "intake"
            and job.request.parent == 1
            and job.request.request_id == f"intent_{job.request.task_id}"
            and job.request.payload.get("mode") == "main"
            and job.request.payload.get("previous") is None
        )
        extraction = (
            not recompose
            and job.schema.key == RoundKey("I01")
            and job.request.run_id == "intake"
            and job.request.parent == 1
            and job.request.request_id == f"I01_{job.request.task_id}"
            and job.request.payload.get("batch") == job.step
        )
        scope = job.request.payload.get("scope", {})
        legacy = (
            recompose
            and _book_outline(job)
            and job.schema.key == RoundKey("P02", "book")
            and scope.get("diagnose") is True
            and "read" not in scope
            and "indexed" not in scope
        )
        require(
            job.attempt == 1
            and (
                legacy
                or (
                    job.purpose == "summary"
                    and (
                        resolution
                        or extraction
                        or intent
                        or (
                            recompose
                            and job.schema.key == RoundKey("I03", "compare")
                            and can_reread(job)
                        )
                    )
                )
            ),
            "reread_scope",
        )
        task = job.request.task_id
        last = self.service.latest(task)
        require(
            last and last.attempt == 2 and last.state in ("fragment", "complete"), "reread_source"
        )
        first = self.service.attempt(task, 1)
        saved = journal.load(self.service.db, first) if first else None
        require(
            saved
            and (
                saved.status == "truncated"
                or (
                    not extraction
                    and not intent
                    and saved.status == "schema_error"
                    and saved.result.status == "ok"
                )
            ),
            "reread_source",
        )
        if intent:
            # Meter validation below must only reread already settled charges.
            require(
                self.accounting
                and self.accounting.ledger.db.read(
                    lambda c: (
                        c.execute(
                            """SELECT count(*) FROM model_attempts WHERE book=? AND call_id IN (?,?)
                           AND state='settled' AND held=0 AND usage IS NOT NULL""",
                            (job.request.book_id, first.call_id, last.call_id),
                        ).fetchone()[0]
                        == 2
                    )
                ),
                "unreconciled",
            )
        follow, packet = self._reread_packet(
            job,
            expected,
            length=saved.status == "truncated",
            resolution=resolution and saved.status == "schema_error",
        )
        require(last.input_sha256 == packet.frozen.fingerprint, "request_changed")
        reply = journal.load(self.service.db, last)
        require(not isolate or (resolution and not recompose), "reread_scope")
        if recompose or (isolate and reply and reply.status == "schema_error"):
            require(last.state == "complete", "reread_source")
            for request, frozen, entry in (
                (job, self.prepare(job), saved),
                (follow, packet, reply),
            ):
                if isolate and request is job and entry.status == "truncated":
                    self._length_receipt(request, frozen, entry)
                    continue
                require(
                    entry
                    and entry.status == "schema_error"
                    and entry.result.status == "ok"
                    and entry.key == request.schema.key
                    and entry.fingerprint == frozen.compiled.fingerprint
                    and entry.result.model == frozen.wire.route.model
                    and entry.result.usage,
                    "reread_source",
                )
                meter = self.accounting
                require(
                    meter
                    and meter.ledger.settle(
                        meter.request(request, frozen, self.budget), entry.result.usage
                    )
                    is not None,
                    "unreconciled",
                )
            return "schema_error"
        self._length_receipt(follow, packet, reply)
        if last.state == "fragment":
            require(
                self.service.reconcile(
                    claim(task), last, reply.result_ref, block=("truncated", "rebuild")
                ),
                "reconcile_required",
            )

        return "truncated"

    def _length_receipt(self, job, base, saved):
        require(
            saved
            and saved.status == saved.result.status == "truncated"
            and saved.key == job.schema.key
            and saved.fingerprint == base.compiled.fingerprint
            and saved.result.model == base.wire.route.model
            and saved.result.usage
            and saved.result.reply
            and saved.result.reply.finish_reason == "length",
            "reread_source",
        )
        if _trial_review(job):
            # No verdict, even in part. A valid refusal must never be retried.
            usage = saved.result.usage
            require(
                not saved.result.reply.content
                and usage.completion_tokens == usage.reasoning_tokens == base.wire.route.max_output,
                "reread_source",
            )
        meter = self.accounting
        require(
            meter
            and meter.ledger.settle(meter.request(job, base, self.budget), saved.result.usage)
            is not None,
            "unreconciled",
        )

    def reread(
        self,
        job: Job,
        lease: Lease,
        *,
        expected: str,
        check,
        write,
        length=False,
        resolution=False,
        expired=None,
    ) -> Delivery:
        """An explicit replacement is distinct from an ordinary semantic reread."""
        follow, packet = self._reread_packet(job, expected, length=length, resolution=resolution)
        if expired is not None:
            prior = self.service.latest(job.request.task_id)
            require(
                self.accounting
                and self.accounting.replace_unknown
                and _commission_review(job)
                and job.schema.key == RoundKey("I03", "compare")
                and not length
                and not resolution
                and prior
                and prior.state == "unknown"
                and prior.attempt == follow.attempt == 2
                and expired
                == prior.call_id
                == prior.reservation
                == prior.input_sha256
                == packet.frozen.fingerprint
                and self.service.runtime.clock.utc_now() >= prior.deadline,
                "recovery_scope",
            )
            follow = replace(follow, attempt=3)
            packet = self._seal(follow, self.prepare(follow).compiled, False, reread_of=expected)
        return self._dispatch(follow, lease, packet, packet.frozen.fingerprint, check, write)

    def recover_read(self, job, expected, claim):
        """Rebuild one failed intake tool decision, never a return, refusal or unknown call."""
        require(_commission_review(job) and job.schema.key.card == "B03", "reread_scope")
        service, task = self.service, job.request.task_id
        latest = service.latest(task)
        require(latest and latest.attempt in (2, 3), "reread_source")
        first, second = (service.attempt(task, n) for n in (1, 2))
        require(first and second and second.state in ("fragment", "complete"), "reread_source")
        saved = journal.load(service.db, first)
        require(saved and saved.status in ("schema_error", "truncated"), "reread_source")
        follow, packet = self._reread_packet(
            job, expected, length=saved.status == "truncated", resolution=False, pin_second=True
        )
        require(second.input_sha256 == packet.frozen.fingerprint, "request_changed")
        if saved.status == "schema_error":
            base = self.prepare(job)
            meter = self.accounting
            require(
                saved.result.status == "ok"
                and saved.result.model == base.wire.route.model
                and saved.result.usage
                and meter
                and meter.ledger.settle(meter.request(job, base, self.budget), saved.result.usage)
                is not None,
                "unreconciled",
            )
        stopped = journal.load(service.db, second)
        self._length_receipt(follow, packet, stopped)
        used = stopped.result.usage
        require(
            not stopped.result.reply.content
            and used.completion_tokens == used.reasoning_tokens == packet.wire.route.max_output,
            "reread_source",
        )
        goal, *records = job.blocks
        instruction = (
            "本轮只决定是否需要额外原段。锚段原文已给出。不要做后续逐项裁定，也不要猜人物动机。"
            "未规定的细节留给创作。只输出一个决定。已有依据足够交回核查时选继续。"
            "若材料本身阻碍核查，退回并按对应 M 编号、锚段号及段内唯一原句举证。"
        )
        if job.tools:
            instruction += "确需邻段时可回读原段，只取所列偏移范围内尚未覆盖的部分，0 是本段。"
        retry = replace(
            job,
            attempt=3,
            step=follow.step + 1,
            blocks=(replace(goal, text=goal.text + instruction), *records),
        )
        rebuilt = self._seal(
            retry, self.prepare(retry).compiled, False, reread_of=second.input_sha256
        )
        if latest.attempt == 3:
            require(
                latest.input_sha256 == rebuilt.frozen.fingerprint
                and latest.state == "complete"
                and (entry := journal.load(service.db, latest))
                and entry.status == "accepted",
                "extraction_rejected",
            )
        elif second.state == "fragment":
            require(
                service.reconcile(
                    claim(task), second, stopped.result_ref, block=("truncated", "rebuild")
                ),
                "reconcile_required",
            )

        def deliver(lease, check, write):
            return self._dispatch(retry, lease, rebuilt, rebuilt.frozen.fingerprint, check, write)

        return deliver

    def _reread_packet(self, job, expected, *, length, resolution, pin_second=False):
        require(
            (job.purpose == "summary" or _book_outline(job) or (length and _trial_review(job)))
            and (
                (
                    resolution
                    and not length
                    and job.schema.key in (RoundKey("I02"), EXTENDED_EXTRACT)
                    and job.attempt == 1
                )
                or (not resolution and (_can_reread_length(job) if length else can_reread(job)))
            ),
            "reread_scope",
        )
        require(not length or job.attempt == 1, "reread_scope")
        original, saved, follow = self._followup(
            job, expected, "truncated" if length else "schema_error"
        )
        if pin_second:
            require(_commission_review(job) and job.schema.key.card == "B03", "reread_scope")
            follow = replace(follow, attempt=2)
        if length:
            self._length_receipt(job, original, saved)
        compiled = original.compiled
        if resolution:
            # The rejected payload is discarded. Only static instructions change.
            meter = self.accounting
            require(
                meter
                and saved.result.status == "ok"
                and saved.result.usage
                and saved.result.model == original.wire.route.model
                and meter.ledger.settle(
                    meter.request(job, original, self.budget), saved.result.usage
                )
                is not None,
                "unreconciled",
            )
            rules, *records = job.blocks
            if job.schema.key == EXTENDED_EXTRACT:
                require(
                    follow.attempt == 2
                    and rules.slot == "委托版"
                    and isinstance(rules.source, RecordRef),
                    "reread_source",
                )
                reminder = (
                    "本轮独立重读原材料。只给一个标准 JSON 对象，无围栏、前后说明、注释或尾逗号。"
                    "键与字符串用英文双引号。引句中如有英文双引号、反斜杠或换行，"
                    "按 JSON 规则转义，解析后必须逐字还原原句。逐项检查括号、引号与数组是否闭合。"
                )
                follow = replace(
                    follow, blocks=(replace(rules, text=rules.text + reminder), *records)
                )
                return follow, self._seal(
                    follow, self.prepare(follow).compiled, False, reread_of=expected
                )
            require(
                rules.slot == "候选与原句" and isinstance(rules.source, RecordRef), "reread_source"
            )
            reminder = (
                "本轮独立重新核对，严格保留原始记录。对照每项候选号逐一核实，原称和说者逐字照抄该候选的原称与内容字段，"
                "引句按该候选对应段号完整照录，连标点也保留。互斥候选和可能所指只写本批其他编号。"
                "不同事实提及同一个名字时，不要仅凭名字合并，保持不同指分开保留这些记录，保留对象列全本组编号。"
                "暂待辨认组的保留对象为空，每一成员另给一条未定项，可能读法非空。没有关联事项就不要编关系。"
                "关系只按关系目录逐条转写，组内含来源和两端，跨组复用同一候选须完整复用相同的原称资料。"
                "不要省略记录，不要把缺证判断成已证实。"
            )
            follow = replace(follow, blocks=(replace(rules, text=rules.text + reminder), *records))
            compiled = self.prepare(follow).compiled
        elif _book_outline(job):
            from .outline import indexed

            follow = indexed(job, follow)
            compiled = self.prepare(follow).compiled
        elif _commission_review(job) and job.schema.key.card == "B03":
            goal, *rest = job.blocks
            require(goal.slot == "任务" and rest[-1].slot == "回执和余额", "reread_source")
            reminder = (
                "沿用本轮材料编号 M1 等，独立复核。退回时段号用对应锚段号，"
                "引句必须在该材料锚段中逐字出现且仅出现一次。"
            )
            if length:
                reminder += (
                    "上次长度不足，独立重判，不续接残稿。只判断委托核对能否继续，"
                    "不代做逐项核对。回读已覆盖的原段无需再读。仍缺依据可退回，按本轮协议只给一项决定。"
                )
            if job.tools:
                reminder += (
                    "要回读时，起止偏移均按所选 M 编号单独标明的偏移范围填写，"
                    "不得填绝对段号、越过边界或重复窗口。已回读的原文和已有回执一并考虑。"
                )
            follow = replace(follow, blocks=(replace(goal, text=goal.text + reminder), *rest))
            compiled = self.prepare(follow).compiled
        elif _commission_review(job):
            from .outline import commission_index

            follow = commission_index(job, follow)
            compiled = self.prepare(follow).compiled
        elif job.schema.key == RoundKey("I03", "compare"):
            # Index only the already-visible evidence. Shared sentences still need
            # a separate decision for each interpretation they are meant to support.
            *records, rules = job.blocks
            require(rules.slot == "范围", "reread_source")
            (claims,) = (b for b in records if b.slot == "候选与归并")
            indices = [
                (n["编号"], i, e["段号"])
                for n in json.loads(claims.text)
                for i, e in enumerate(n["依据"], 1)
            ]
            items = "、".join(f"{n}/{i}/{p}" for n, i, p in indices)
            reminder = (
                f"。逐项核对须有{len(indices)}行。按解释编号/该解释内第几条依据/来源段号依次为{items}。"
                "候选号或漏项只填解释编号的十进制字符串，不用对应候选号。原句逐字取该行依据的引句，"
                "同一句被多条解释引用也逐条判断。被影响事项只列本轮其他解释编号，没有填空数组。"
                "范围填本轮段号。证据不足据实撤下相应推断，待补原句留空，勿增设其他任务。"
            )
            follow = replace(follow, blocks=(*records, replace(rules, text=rules.text + reminder)))
            compiled = self.prepare(follow).compiled
        elif job.schema.key == RoundKey("I04"):
            # Retain every supplied paragraph and the original visibility boundary.
            require(job.blocks and job.blocks[0].slot == "委托", "reread_source")
            rules, *records = job.blocks
            reminder = (
                "上轮长度不足。请独立重读，不续接残稿。只提对写作有影响的核心意图，避免反复分析和罗列所有候选。"
                "每条失效条件必须具体写出何时不再适用。明确项只对应一个已核准编号，强度原样取该候选的类别，"
                "解释、依据引句均用该编号的同一条完整原句。不要将推断当成明确要求。"
                "判断依据只引委托原段，查过段号填实际段号。无须公开的内容可见短版留空数组。"
            )
            if not length:
                reminder = (
                    "请按实际任务重新核对。若仅重拟可见短版，三个私有列表（整书意图、叙述与阅读感受、可变处和待辨处）"
                    "全部填空数组，程序沿用上一轮已核私有解释。可见短版只可选公开范围清单中与上一轮明确项一致的原句，"
                    "获准清单为空则可见短版也必须填空数组。"
                )
            follow = replace(follow, blocks=(replace(rules, text=rules.text + reminder), *records))
            compiled = self.prepare(follow).compiled
        elif job.schema.key == RoundKey("L01"):
            # Keep the original batch and receipt intact. Only this follow-up has the reminder.
            require(job.blocks and job.blocks[0].slot == "版本", "reread_source")
            rules, *records = job.blocks
            reminder = (
                "本轮重新核对同一批，按示例补齐全部字段，不改键名和类型。人物的在场、听见、误解均填非空文字，"
                "未知写不明。声音的原句是引证对象数组。关系项用从、至、原状、变化、引证，从和至填人物号。"
                "编号填整数，续前场和未完填布尔值。没有项目的列表填[]，不填null。"
            )
            follow = replace(follow, blocks=(replace(rules, text=rules.text + reminder), *records))
            compiled = self.prepare(follow).compiled
        return follow, self._seal(follow, compiled, False, reread_of=expected)

    def _correction(self, job, expected, check, *, reviewed):
        original, saved, follow = self._followup(
            job, expected, "repair_required", reviewed=reviewed
        )
        require(saved.result.reply, "repair_source")
        correction = original.decode(job, saved.result.reply, check)
        require(isinstance(correction, Repair), "repair_source")
        if reviewed:
            follow = replace(follow, repair_of=job.attempt)
        packet = self._seal(
            follow, correction.prompt, reviewed, original=original, correction=correction
        )
        return follow, packet

    def corrected(self, job: Job, *, expected: str, check) -> Job:
        """Prepare a W03 correction for separate W01 review, with no transport or grant."""
        require(expected, "repair_source")
        follow, _ = self._correction(job, expected, check, reviewed=True)
        return follow

    def repair(self, job: Job, lease: Lease, *, expected: str, check, write) -> Delivery:
        """Reconstruct one format-only correction from the persisted original response."""
        follow, packet = self._correction(job, expected, check, reviewed=False)
        return self._dispatch(follow, lease, packet, packet.frozen.fingerprint, check, write)

    def _dispatch(self, job, lease, packet, expected, check, write):
        require(packet.frozen.fingerprint == expected, "request_changed")
        self._recheck(job, packet)
        req = job.request
        bound = replace(req, payload={"request": req.fingerprint, "packet": expected})
        receipt = self.committer.lookup("dispatch", bound)
        if receipt is None:
            service = self.service
            require(
                service.db.read(service.guard(lease, req))
                and self.committer.current() == req.expected,
                "stale",
            )
            prior = service.latest(req.task_id)
            if prior and prior.attempt == job.attempt:
                accepted, ref = self._restore(job, lease, packet, prior, check)
            else:
                require(job.attempt == (prior.attempt + 1 if prior else 1), "attempt_changed")
                if prior and prior.state == "complete":
                    require(
                        (
                            packet.correction is not None
                            and packet.original.frozen.fingerprint == prior.input_sha256
                        )
                        or packet.reread_of == prior.input_sha256,
                        "completed_attempt",
                    )
                call, result = self._send(job, lease, packet, prior)
                accepted, ref = self._receive(job, lease, packet, call, result, check)
            self._recheck(job, packet)

            def consume(c, current):
                row = graph.current(c, req.book_id, req.task_id)
                require(row["result_ref"] == ref, "wrong_result")
                change = write(c, current, accepted, ref)
                graph.approve(c, req.book_id, req.task_id)
                return change

            live = service.guard(lease, bound)

            def guard(c):
                if not live(c):
                    return False
                for item in (packet.original, packet):
                    if item is not None:
                        self.authority.confirm(
                            req, item.compiled, item.permissions, reviewer=job.reviewer
                        )
                self._approval(job, packet, c)
                return True

            receipt = self.committer.apply(
                "dispatch", bound, guard=guard, write=consume, attempt=job.attempt
            )
        return Delivery(receipt, packet.compiled.fingerprint, expected)
