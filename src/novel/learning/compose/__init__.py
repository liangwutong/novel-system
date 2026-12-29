"""G12. Build an exact example-bearing host message without sending or granting it."""

import unicodedata
from dataclasses import asdict, dataclass, field, replace

from novel.core.material import RecordRef, Request
from novel.core.rights import Action, Reader, Use
from novel.core.rights.policy import digest, fingerprint, require
from novel.gateway.dispatch import Job
from novel.gateway.dispatch.authority import Authority
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Compiled, CompileError, External, compile_prompt
from novel.prompts.compile.materials import visible

from .links import Link, Offer, alternatives, receipts

__all__ = ["Composer", "Package", "Target", "Offer", "Link", "KeepOriginal", "receipts"]


class KeepOriginal(PermissionError):
    """No authorized example for a reading-only round. The caller retains the book's own plan."""


@dataclass(frozen=True, slots=True)
class Target:
    job: Job = field(repr=False)
    identity: str
    offers: tuple[Offer, ...] = field(repr=False)
    original: RecordRef | None = field(default=None, kw_only=True)
    prohibited: tuple[str, ...] = field(default=(), repr=False, kw_only=True)
    focus: str = field(default="", kw_only=True)


@dataclass(frozen=True, slots=True)
class Package:
    job: Job = field(repr=False)
    compiled: Compiled = field(repr=False)
    identity: str
    original: RecordRef | None
    links: tuple[Link, ...]
    permissions: tuple[str, ...]
    withdrawn: bool

    @property
    def fingerprint(self):
        return fingerprint(
            [
                self.identity,
                self.compiled.fingerprint,
                self.permissions,
                asdict(self.original) if self.original else None,
                [asdict(x) for x in self.links],
                asdict(self.job.reviewer),
                self.job.stream,
                self.job.chapter,
                self.job.scene,
                self.job.step,
                self.job.attempt,
                self.job.profile.fingerprint if self.job.profile else None,
            ]
        )

    def verify(self, packet):
        """Compare T05's actual preparation. A match does not stand in for W01."""
        require(
            packet.compiled == self.compiled
            and packet.permissions == self.permissions
            and packet.wire.key == self.job.schema.key
            and packet.wire.route == self.job.schema.route
            and packet.wire.stream == self.job.stream,
            "different_recipient_message",
        )


_QUESTIONS = {
    "停顿": "怎样用停顿表现犹豫？",
    "对白": "对方的哪一句话或哪个动作让下一句接得上？",
    "动作": "从哪一个动作开始，旁人的反应发生了变化？",
    "叙述距离": "叙述在何处靠近人物，又在何处退开？",
}


def _fold(text):
    return "".join(x for x in unicodedata.normalize("NFKC", text).casefold() if x.isalnum())


def _local(target, request, key):
    require(type(target) is Target and type(target.job) is Job, "unregistered_target")
    digest(target.identity)
    job = target.job
    writer = key.card == "W04"
    require(
        job.request.fingerprint == request.fingerprint
        and job.schema.key == key
        and job.receiver.role == key.card
        and job.reviewer
        and job.reviewer.role == "W01"
        and job.purpose == ("writer" if writer else "planning")
        and job.external is None
        and not job.tools
        and not job.focus
        and not job.review_items,
        "wrong_recipient",
    )
    require(
        visible(request, key, job.blocks, job.purpose, job.cutoff, job.moment) == job.blocks,
        "extra_material",
    )
    merged = key.mode == "merge"
    if not writer:
        require(
            type(target.original) is RecordRef and target.original.book_id == request.book_id,
            "missing_original",
        )
    for b in job.blocks:
        require(
            b.scope != "anonymous" and (b.scope != "proposal" or (merged and b.slot == "本案")),
            "excluded_plan",
        )
        if isinstance(b.source, RecordRef):
            require(
                b.source.category
                not in {"弃案", "落选", "试稿", "试写", "试写结果", "评分", "选例分析"},
                "excluded_plan",
            )
        if target.original:
            require(
                (b.source == target.original) == (merged and b.slot == "本案"), "wrong_original"
            )
    if merged:
        require(any(b.slot == "本案" for b in job.blocks), "missing_original")
    # Private names supplied by the book's disclosure screen never go to the model as instructions.
    text = _fold("".join(b.text for b in job.blocks))
    require(not any(_fold(x) and _fold(x) in text for x in target.prohibited), "foreign_fact")
    return job


def compile_material(job, external):
    return compile_prompt(
        job.request,
        job.schema.key,
        job.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=job.cutoff,
        moment=job.moment,
        external=external,
        budget=job.budget,
        addons=job.addons,
        focus=job.focus,
        tools=job.tools,
        output_format=job.schema.output_format,
        reviewer_provider=job.reviewer.provider if job.reviewer else None,
        route=job.schema.route,
    )


class Composer:
    def __init__(self, authority, *, resolve, learned):
        require(
            type(authority) is Authority and type(authority.reader) is Reader, "reader_required"
        )
        self.authority = authority
        self.resolve = resolve
        self.learned = learned

    def prepare(self, request, key, *, withdraw=False, approved=None):
        require(
            type(request) is Request and type(key) is RoundKey and type(withdraw) is bool,
            "wrong_recipient",
        )
        spec = load_registry().rounds.get(key)
        reader = self.authority.reader
        require(
            spec and spec.external != "never" and reader.project == request.book_id,
            "wrong_recipient",
        )
        target = self.resolve(request, key)
        job = _local(target, request, key)
        if target.offers and not withdraw:
            use = Use(
                reader.subject,
                reader.project,
                job.purpose,
                Action.EXAMPLE,
                job.receiver,
                job.reviewer,
            )
            question = _QUESTIONS.get(target.focus) if key.card == "W04" else None
            for links, selections in alternatives(target, self.learned(target.identity)):
                ext = External(reader, use, selections, question)
                try:
                    compiled = compile_material(job, ext)
                except CompileError as error:
                    if str(error) != "split_required":
                        raise
                    continue
                # T02 can omit the writer's question. If any ranges were dropped instead,
                # try the next independently approved complete unit from the receipt.
                if compiled.reading and compiled.reading.selections == selections:
                    chosen = job.with_selection(ext, compiled)
                    return self._seal(target, chosen, compiled, links, False, approved)
                if compiled.reading is None:
                    job = job.with_selection(ext, compiled)
        if spec.external == "required" or (
            key.card == "P07" and not any(b.slot == "获准变化或阅读材料" for b in job.blocks)
        ):
            raise KeepOriginal("retain_original")
        return self._seal(target, job, compile_material(job, None), (), withdraw, approved)

    def _seal(self, target, job, compiled, links, withdraw, approved):
        require(
            bool(links) == ("L08" in compiled.template.parts) == bool(compiled.reading),
            "missing_example",
        )
        profile = job.profile
        if profile and profile.plan and profile.template != compiled.template.digest:
            # Story templates are pinned before G12. Only the L08 bit may change here.
            # The gateway still requires the exact separately registered profile.
            chosen = replace(profile, template=compiled.template.digest)
            require(profile.variant != chosen.variant, "wrong_example_profile")
            job = replace(job, profile=chosen)
        pins = self.authority.check(job.request, compiled, reviewer=job.reviewer)
        result = Package(job, compiled, target.identity, target.original, links, pins, withdraw)
        require(approved is None or approved == result.fingerprint, "stale_approval")
        return result

    def recheck(self, package):
        require(type(package) is Package, "wrong_package")
        return self.prepare(
            package.job.request,
            package.job.schema.key,
            withdraw=package.withdrawn,
            approved=package.fingerprint,
        )
