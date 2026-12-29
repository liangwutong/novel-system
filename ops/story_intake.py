"""D01–D12. Resume one commission up to the adopted first chapter, before any prose."""

from contextlib import contextmanager
from dataclasses import dataclass

from novel.book.extract import Extraction
from novel.book.intent import Intention
from novel.book.resolve import Resolution
from novel.book.verify import Verification
from novel.bootstrap import intake
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import build_runtime
from novel.core.material import RecordRef, Source, TextVersion
from novel.core.material.model import MaterialError, check
from novel.memory.opening import Opening
from novel.planning.book import BookPlan
from novel.planning.chapter import ChapterPlan
from novel.planning.comparison import Comparison
from novel.planning.ending import Closing
from novel.planning.volume import VolumePlan, next_chapter
from novel.prompts.compile import Block
from novel.verify import titles
from novel.workflow.lease import LeaseService


@contextmanager
def submission(config, request_id, outline, attachments, output, *, runtime=None, **options):
    """Submit the original files, then bind the gateway to the returned book identity."""
    if runtime is None:
        runtime = build_runtime(config)
    receipt = intake.submit(
        config, request_id, outline, attachments, output, runtime=runtime, **options
    )
    book = receipt["book_id"]
    with book_database(config, book) as db:
        yield LeaseService(db, runtime), book_store(config, book)


@dataclass(frozen=True, slots=True)
class Originals:
    """D01 uses global paragraph numbers, but a quotation always belongs to one file."""

    files: dict[Source, TextVersion]
    count: int

    def version(self, ref):
        version = self.files.get(ref.source)
        check(version is not None, "wrong_commission_source")
        return version

    def verify(self, ref):
        return self.version(ref).verify(ref)


def _advance(worker):
    # Intake can enroll several independent batches. Later rounds depend on the previous verdict.
    while steps := worker.schedule():
        for step in steps:
            worker.execute(step)


def opening(gateway, store, receivers, *, profiles=None, intent_profiles=None, broker=None):
    """Read and verify D01 originals. Return the D06 snapshot, never an outline as a plan."""
    service = gateway.service
    head = gateway.committer.current()
    check(store.owner_id == service.book and head and not head.last_chapter, "first_chapter_only")
    if not head.memory:
        profiles = profiles or {}
        for worker, role in ((Extraction, "I01"), (Resolution, "I02")):
            profile = profiles.get((role, "main"), profiles.get(role))
            _advance(worker(gateway, store, receivers[role], profile=profile))
        _advance(Verification(gateway, store, receivers, profiles=profiles, broker=broker))
        _advance(
            Intention(
                gateway, store, receivers, profiles=intent_profiles or profiles, broker=broker
            )
        )
    return Opening(service, store).publish().actual


def _adopt(worker, alternate=None):
    if alternate is not None and worker.status() != "adopted":
        # Only an independent, complete first draft can open a learning question.
        while worker.status() in ("main", "batch"):
            (step,) = worker.schedule()
            worker.execute(step)
        return alternate(worker).actual
    _advance(worker)
    status = worker.status()
    check(status in ("comparison", "adopted"), f"{worker.level}_{status}")
    return worker.adopt().actual


def ordinal(book):
    """Internal title identity for a book using sequence numbers, even if export hides them."""
    ref = RecordRef(book, "目录规则", 1, 1)
    return titles.Policy(
        "序号",
        Block("委托", "按卷章顺序编号。", ref),
        Block("私有依据", "目录编号不含情节信息。", ref, scope="private"),
    )


class ClosingStopped(MaterialError):
    """The previous stage is intact. Do not issue a P07 task for this decision."""


def closing_hold(c, head):
    """Reopen a non-progressing F03 decision before checking budgets or probing models."""
    from novel.planning import ending
    from novel.planning.scale import read_spec

    pos = next_chapter(c, head, head.last_chapter + 1)
    if not pos.ending:
        return {}
    turns = ending.history(c, head, pos)
    if not turns or (reason := turns[-1].decision["next"]) in ("review", "P07"):
        return {}
    info = dict(blocked=reason, next_role="F03", task=pos.task, resume_when="closing_review")
    if reason == "replan":
        change = ending.rearrangement(head, pos, turns, read_spec(c, head.book_id))
        info.update(
            resume_when="replan_unlocked",
            rearrangement=dict(
                direction=change.direction,
                start=change.start,
                planned_end=change.planned_end,
                fixed=change.fixed,
                receipt=change.receipt,
            ),
        )
    elif reason == "read":
        info.update(
            resume_when="closing_evidence", records=list(getattr(turns[-1].value, "待核范围", ()))
        )
    return info


def start(
    gateway,
    store,
    receivers,
    comparison,
    *,
    profiles=None,
    intent_profiles=None,
    broker=None,
    terms=None,
    through="D12",
    alternate=None,
    open_volume=None,
):
    """Use the same C08 comparison and T10 profiles as the downstream writer workflow."""
    check(through in ("D09", "D10", "D12"), "unsupported_stage")
    check(isinstance(comparison, Comparison), "comparison_required")
    args = gateway, store, receivers
    opening(*args, profiles=profiles, intent_profiles=intent_profiles, broker=broker)
    planning = dict(comparison=comparison, profiles=profiles, terms=terms)
    overall = _adopt(BookPlan(*args, **planning), alternate if through == "D09" else None)
    if through == "D09":
        return overall
    volume = _adopt(VolumePlan(*args, **planning), alternate if through == "D10" else None)
    chapter = ChapterPlan(*args, **planning)
    if gateway.committer.current() == volume:
        if open_volume:
            open_volume(volume)
        else:
            titles.Titles(gateway, receivers).opening(volume, ordinal(volume.book_id)).result()
    if through == "D10":
        return volume
    if gateway.committer.current() == volume:
        position = gateway.service.db.read(lambda c: next_chapter(c, volume, 1))
        if position.ending:
            closing = Closing(*args, profiles=profiles)
            _advance(closing)
            status = closing.status()
            if status != "P07":
                raise ClosingStopped(f"closing_{status}")
    return _adopt(chapter)
