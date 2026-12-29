"""Dispatch one absolute chapter or a bounded prefix. ROAD stays a no-example control."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace

from novel.bootstrap.flash import require
from novel.core.material import Citation, Domain, RecordRef
from novel.core.rights import Reader
from novel.delivery.prefix import Prefix, PrefixDelivery, PrefixReview, latest_prefix
from novel.gateway.dispatch.authority import Authority
from novel.learning.question import Desk, Topic
from novel.learning.question import Permit as StudyPermit
from novel.library.read import Ref
from novel.library.selection import Selector
from novel.memory.replay import frames, progress
from novel.planning import book, chapter, volume
from novel.planning.comparison import Comparison
from novel.planning.ending import Closing
from novel.planning.handoff import Handoff
from novel.planning.handoff import ledger as handoffs
from novel.prompts import RoundKey, load_registry
from novel.storage.sqlite import sources
from novel.verify import titles
from novel.workflow import graph
from novel.workflow.continue_book.run import DraftContext
from novel.writing.examples import Access, Examples, Voice

from . import story_baseline as road
from . import story_titles
from .story_comparison import for_book
from .story_draft import first, runner
from .story_gateway import assemble, check_holds, standard_roles
from .story_intake import _adopt, _advance, closing_hold, ordinal

# (purpose, actual receivers including the reviewer, permitted derived record kinds).
# All direct source excerpts are independently re-located below.
_PLAN = ("章计划", "场接续")
_REVIEW = ("审件", "首稿实发", "场稿实发", "返修实发", "重编前实发")
_JOBS = {
    "volume_": ("planning", ("P03", "P02"), ("全书计划", "分卷计划", "卷方案轮")),
    "chapter_": ("planning", ("P07", "P02"), ("分卷计划", "章方案轮")),
    "公开": ("planning", ("P08",), _PLAN),
    "直写": ("writer", ("W04", "W01"), (*_PLAN, "执笔任务")),
    "审直写": ("review", ("W01",), (*_PLAN, *_REVIEW)),
    "补稿": ("writer", ("W04", "W01"), (*_PLAN, "执笔任务")),
    "审补稿": ("review", ("W01",), (*_PLAN, *_REVIEW)),
    "提取": ("summary", ("V01",), (*_PLAN, "候选", "场稿")),
    "核章": ("review", ("V02",), ("候选", "语义查证")),
    "返修": ("writer", ("V04", "W01"), ("修订单", "试改单")),
    "审返修": ("review", ("W01",), (*_REVIEW, "修订单", "试改单")),
    "语义": ("review", ("V06", "B03"), ("语义复核",)),
    "试读": ("review", ("W05", "W06", "W01"), ("试读", "盲读")),
    "审读": ("review", ("W01",), (*_REVIEW, "审读")),
}


_STUDY = {
    "L04_": ("planning", ("L04",), (*_PLAN, "公开任务")),
    "W01_": ("review", ("W01",), ("公开任务", "学习审核")),
}


@dataclass(frozen=True, slots=True)
class WriterStudy:
    """Bind a separate learning book's grants. The selector only receives W01-released bytes."""

    reader: Reader
    comparison: Comparison
    access: Callable[[Topic], StudyPermit | None]
    selector: Callable[[bytes], Selector]
    rights: Callable[[Ref], Access | None]

    def drafting(self, story):
        profiles, receivers = story.profiles, story.receivers
        key = RoundKey("W04")
        digest = load_registry(key).resolve(key, route=profiles[key].route, external=True).digest
        desk = Desk(
            story.gateway,
            story.gateway,
            self.access,
            receivers["L04"],
            receivers["W01"],
            plan_profile=profiles["L04"],
            review_profile=profiles["W01"],
        )

        def examples(unit):
            # A selected package belongs to one writer task only, including across scenes.
            return Examples(
                desk,
                self.selector,
                self.rights,
                voice=Voice(follow_viewpoint=True),
                profile=profiles[key, digest],
                comparison_reader=self.comparison.checks.library,
            )

        return lambda snapshot, plan: DraftContext(examples=examples)


def _jobs(stage, reader):
    if stage == "F05":
        return {"整核": ("review", ("F05",), ("定稿核验",))}
    if stage in ("F03", "unit_plan"):
        closing = {"closing_": ("planning", ("F03", "P02"), ("分卷计划", "收束轮"))}
        if stage == "unit_plan":
            closing.update({k: _JOBS[k] for k in ("volume_", "chapter_")})
        return closing
    if stage == "P03":
        return {"volume_": _JOBS["volume_"]}
    jobs = _JOBS if reader is None else _JOBS | _STUDY
    if stage == "F04":
        return jobs | {"终核": ("review", ("F04",), ("候选",))}
    return jobs


def _authority(service, store, original, pages, *, reader=None, stage=None):
    jobs = _jobs(stage, reader)
    source, pin, head = original
    final = {p.version.text.source: p.version for p in pages}
    drafts = {}

    def lookup(req, block, who, purpose):
        suffix = str(req.task_id)
        route = req.request_id.removesuffix(suffix)
        s = req.expected
        if (
            route not in jobs
            or req.request_id != route + suffix
            or req.run_id != "planning"
            or req.book_id != service.book
            or s.book_id != service.book
            or s.commission != head.commission
            or s.last_chapter != head.last_chapter
            or (route in ("终核", "整核") and s != head)
            or bool(req.branch) != (route not in ("volume_", "chapter_", "closing_", "整核"))
            or who != replace(road.RECEIVER, role=who.role)
        ):
            return None
        use, roles, kinds = jobs[route]
        if purpose != use or who.role not in roles:
            return None
        ref = block.source
        if type(ref) is RoundKey:
            if ref.card != who.role:
                return None
            if (
                block.scope == "repair"
                and block.reason
                or who.role == "B03"
                and block.scope == "tools"
            ):
                return pin
            return None
        if route in ("终核", "整核"):
            if route == "整核":
                expected = RecordRef(service.book, "定稿核验", s.last_chapter, s.memory)
                return (
                    pin
                    if ref == expected
                    and block.scope == "private"
                    and block.cutoff == s.last_chapter
                    else None
                )
            candidate = type(ref) is Citation and ref.source.domain == Domain.CANDIDATE
            if block.scope != ("draft" if candidate else "private"):
                return None
        if purpose == "writer" and block.scope not in ("visible", "draft"):
            return None
        if type(ref) is RecordRef:
            if (
                route == "试读"
                and who.role in ("W06", "W01")
                and block.slot == "语气依据"
                and ref.category == "章计划"
            ):
                return pin if ref.book_id == service.book else None
            if ref.category == "题名" and purpose == "review" and who.role == "W01":
                return (
                    pin
                    if ref.book_id == service.book
                    and block.scope == "private"
                    and block.slot == "既发材料"
                    and block.reason
                    else None
                )
            return pin if ref.book_id == service.book and ref.category in kinds else None
        if type(ref) is not Citation:
            return None
        origin = ref.source
        if origin.owner_id != service.book:
            return None
        if origin.domain == Domain.COMMISSION:
            version = source
        elif origin.domain == Domain.FINAL:
            version = final.get(origin)
        elif origin.domain == Domain.CANDIDATE:
            if (
                origin.branch != req.branch
                or block.scope != "draft"
                or route
                not in (
                    "提取",
                    "核章",
                    "返修",
                    "审返修",
                    "语义",
                    "试读",
                    "审读",
                    "补稿",
                    "审补稿",
                    "终核",
                )
            ):
                return None
            # The first check is outside the commit fence. Cache immutable versions only,
            # so Authority.confirm never re-enters the book database on the writer thread.
            if origin not in drafts:
                drafts[origin] = service.db.read(
                    lambda c: sources.load(c, store, origin, branch=req.branch)
                )
            version = drafts[origin]
        else:
            return None
        return pin if version and version.verify(ref) == block.text else None

    return Authority(lookup, reader)


def _read(c, store, head, *, unit=False):
    require(head.memory and head.plan, "D12_required")
    pages = frames(c, store, head)
    stage, task = progress(c, head)
    if not pages:
        require(head.plan == 3, "D12_required")
        adopted = chapter.results(c, head)
        require(
            adopted.chapter == 1
            and (
                unit
                or not adopted.permit
                and adopted.chapter < adopted.position.volume.book.layout.ends[-1]
            )
            and (
                not adopted.pending
                or (
                    (waiting := graph.current(c, head.book_id, adopted.task))["state"] == "blocked"
                    and waiting["reason"] == "pending_questions"
                )
            ),
            "ordinary_first_required",
        )
        if stage == "intake":
            task = adopted.task
            stage = graph.current(c, head.book_id, task)["acceptance"]
    root = graph.current(c, head.book_id, task)
    info = dict(
        stage="E14" if pages else "D12",
        locked=head.last_chapter,
        receipt=pages[-1].receipt if pages else None,
        next_role=stage,
        terminal=bool(pages and pages[-1].terminal),
    )

    if root["state"] == "blocked":
        info.update(
            stage="E14_pending", task=task, blocked=root["reason"], resume_when=root["resume_when"]
        )
    elif stage == "F03":
        if hold := closing_hold(c, head):
            info.update(stage="E14_pending", **hold)
    elif stage == "F02":
        verdict = handoffs.state(c, store, head).final
        if verdict is not None and not handoffs.ready(verdict):
            info.update(
                stage="E14_pending", blocked="unresolved_handoff", resume_when="review_handoff"
            )
    return pages, info


def resume(
    cfg,
    meter,
    service,
    store,
    original,
    number,
    *,
    send,
    permit,
    replay,
    study: WriterStudy | None = None,
    comparison: Comparison | None = None,
):
    """An acknowledged target is a read, even after a lost lock reply."""
    head = original[2]
    pages, info = service.db.read(lambda c: _read(c, store, head))
    if not send or number <= head.last_chapter:
        return info
    require(number == head.last_chapter + 1, "chapter_gap")
    if "blocked" in info:
        return info
    require(
        not info["terminal"]
        and info["next_role"] in ("P08", "P07", "impact", "P03.rolling", "lock"),
        "outside_ordinary_chapter",
    )
    # Do not let an ordinary advance consume the final D07 slot as a blocked boundary.
    if pages:
        require(
            number < service.db.read(lambda c: book.results(c, head).layout.ends[-1]),
            "outside_ordinary_chapter",
        )
    prefix = latest_prefix(service.db, service.book)
    require(not prefix or prefix["operation"] == "prefix_resume", "not_dispatched")
    with _session(
        cfg, meter, service, store, original, pages, permit, replay, study, comparison
    ) as (args, options):
        if not pages:
            first(*args, **options)
        else:
            runner(*args, **options).run(through=number)
    after = service.db.read(lambda c: graph.head(c, service.book))
    require(head.last_chapter <= after.last_chapter <= number, "unexpected_chapter")
    status = service.db.read(lambda c: _read(c, store, after))[1]
    if status["locked"] < number:
        status["stage"] = "E14_pending"
    return status


def _ready(cfg, meter, service, store, study, comparison):
    check_holds(service, meter)
    if study is not None:
        require(
            comparison is None
            and study.reader.project == service.book
            and study.reader.subject == cfg.subject
            and study.comparison.store is store
            and store.owner_id == service.book,
            "wrong_study_book",
        )
        return study.comparison
    return comparison


@contextmanager
def _session(
    cfg, meter, service, store, original, pages, permit, replay, study, comparison, *, stage=None
):
    comparison = _ready(cfg, meter, service, store, study, comparison)
    if stage in ("unit_plan", "F05"):
        study = None  # Planning the final chapter and F05 receive no EXAMPLE grant.
    reader = study.reader if study else None
    cards = {card for _, roles, _ in _jobs(stage, reader).values() for card in roles}
    rules = story_titles.read(service) if stage not in ("unit_plan", "F05") else {}
    auth = _authority(service, store, original, pages, reader=reader, stage=stage)
    if rules:
        cards.update(("W01", "V05"))
        auth = story_titles.authority(auth, original, rules)
    compare = for_book(cfg, service, store, meter, comparison, frames=pages)
    roles = tuple(
        r
        for r in standard_roles(road.RECEIVER)
        if r.receiver.role in cards
        and (not r.external or (study is not None and r.schema.key == RoundKey("W04")))
        and (r.receiver.role != "B03" or r.schema.key.mode == "V06")
    )
    with compare as comparison:
        story = assemble(
            cfg,
            service,
            auth,
            meter,
            roles,
            permit=permit,
            replay=replay,
        )
        headings = story_titles.Flow(story, rules) if rules else None
        # Resume the same way after an adoption in E14 or N12, before P07
        # changes the snapshot. A rolling refill does not open a volume.
        current = original[2]
        if (
            stage is None
            and pages
            and service.db.read(lambda c: story_titles.opening_due(c, current))
        ):
            if headings:
                headings.opening(current)
            else:
                titles.Titles(story.gateway, story.receivers).opening(
                    current, ordinal(service.book)
                ).result()
        if stage == "F05":
            required = ["F05"]
        elif stage == "unit_plan":
            required = ["F03", ("P02", "closing"), "P07", ("P02", "chapter")]
            if pages:
                required.extend([("P03", "rolling"), ("P02", "volume")])
        else:
            required = ["P08", "W01", "W04", "V01", ("V02", "compare")]
            required.extend([("V06", "main"), *story.profiles["B03", "V06"]])
            if stage == "F04":
                required.append("F04")
            elif pages:
                required.extend([("P03", "rolling"), ("P02", "volume"), "P07", ("P02", "chapter")])
            if study is not None:
                required.append("L04")
        for key in required:
            story.probe(key, send=True)
        args = story.gateway, store, story.receivers, comparison
        options = dict(profiles=story.profiles, drafting=study.drafting(story) if study else None)
        if rules:
            options["headings"] = headings
        yield args, options


def _handoff_rights(head, pin):
    def lookup(req, block, who, purpose):
        if (
            req.expected != head
            or req.book_id != head.book_id
            or req.run_id != "planning"
            or req.branch is not None
            or req.request_id != f"读卷{req.task_id}"
            or who != replace(road.RECEIVER, role="F02")
            or purpose != "planning"
        ):
            return None
        ref = block.source
        if isinstance(ref, RoundKey):
            return pin if ref.card == "F02" and block.scope == "repair" and block.reason else None
        if (
            isinstance(ref, RecordRef)
            and ref.book_id == head.book_id
            and ref.category == "卷末材料"
            and block.scope == "private"
            and block.cutoff == head.last_chapter
        ):
            return pin
        return None

    return Authority(lookup)


def _prior_handoff(c, state):
    rows = c.execute(
        """SELECT r.receipt_id FROM receipts r JOIN successors z USING(book_id,receipt_id)
           WHERE r.book_id=? AND r.operation='handoff' AND r.actual=? AND z.task_id=?""",
        (state.snapshot.book_id, state.snapshot.snapshot_id, state.task),
    ).fetchall()
    require(len(rows) == 1, "wrong_handoff")
    return str(rows[0][0])


def run_prefix(
    cfg,
    meter,
    service,
    store,
    original,
    *,
    send,
    target=None,
    permit,
    replay,
    study: WriterStudy | None = None,
    comparison: Comparison | None = None,
):
    """One bound scope per chapter. No creation, target alteration or implicit confirmation."""
    source, pin, head = original
    require(type(send) is bool and (send or target is None), "wrong_prefix_scope")
    pages, info = service.db.read(lambda c: _read(c, store, head))
    if not send:
        words = sum(pages[-1].request.payload["proof"]["words"][: len(pages)]) if pages else 0
        return dict(info, words=words)
    require(pages and not info["terminal"], "ordinary_lock_required")
    if "blocked" in info and info["blocked"] not in ("prefix_review", "prefix_recheck"):
        return dict(info, stage="N12_pending")

    def checkpoint(state):
        current = state.snapshot
        require(
            current.book_id == head.book_id
            and current.commission == head.commission
            and current.last_chapter >= head.last_chapter,
            "changed_commission",
        )
        return current

    @contextmanager
    def bind(state):
        current = checkpoint(state)
        with _session(
            cfg,
            meter,
            service,
            store,
            (source, pin, current),
            state.frames,
            permit,
            replay,
            study,
            comparison,
        ) as (args, options):
            yield runner(*args, **options)

    def rollover(state):
        current = checkpoint(state)
        active = _ready(cfg, meter, service, store, study, comparison)
        if state.stage == "F02":
            authority = _handoff_rights(current, pin)
            cards = {"F02"}
        else:
            authority = _authority(
                service, store, (source, pin, current), state.frames, stage=state.stage
            )
            cards = {state.stage, "P02"}
        roles = tuple(
            r for r in standard_roles(road.RECEIVER) if r.receiver.role in cards and not r.external
        )
        story = assemble(cfg, service, authority, meter, roles, permit=permit, replay=replay)
        if state.stage == "F02":
            review = Handoff(
                story.gateway, store, story.receivers["F02"], current, profiles=story.profiles
            )
            while tasks := review.schedule():
                for n in tasks:
                    story.probe(review.job(n).profile, send=True)
                    review.execute(n)
            if handoffs.ready(review.result()):
                review.adopt()
            return
        if state.stage == "F03":
            worker = Closing(story.gateway, store, story.receivers, profiles=story.profiles)
            if worker.status() in ("main", "review"):
                for key in ("F03", ("P02", "closing")):
                    story.probe(key, send=True)
                _advance(worker)
            return
        receipt = service.db.read(lambda c: _prior_handoff(c, state))
        with for_book(cfg, service, store, meter, active, frames=state.frames) as checked:
            for key in ("P03", ("P02", "volume")):
                story.probe(key, send=True)
            _adopt(
                volume.NextVolume(
                    story.gateway,
                    store,
                    story.receivers,
                    receipt=receipt,
                    comparison=checked,
                    profiles=story.profiles,
                )
            )

    # At a volume boundary, assemble rechecks the same runtime, grant and account as bind.
    outcome = PrefixDelivery(service, store).run_scoped(bind, target=target, rollover=rollover)
    if isinstance(outcome, Prefix):
        return dict(
            stage="N12_paused",
            locked=outcome.chapter,
            words=outcome.words,
            directory=str(outcome.directory),
            version=outcome.version,
            receipt=outcome.receipt,
        )
    if isinstance(outcome, PrefixReview):
        return dict(
            stage="N12_review", locked=outcome.chapter, words=outcome.words, version=outcome.version
        )
    pending = service.db.read(lambda c: _read(c, store, outcome.snapshot))[1]
    return dict(pending, stage="N12_pending")
