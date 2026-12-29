"""E14/N12 continuation. The chapter lock, never the model, drives the loop."""

from collections.abc import Callable
from dataclasses import dataclass, field

from novel.commit.preflight import Preflight
from novel.commit.publish import Publisher
from novel.core.material.model import check, number
from novel.memory.replay import Replay
from novel.planning import chapter, volume
from novel.verify import extract, overlap, review, revise, titles
from novel.workflow import graph
from novel.writing.draft import DraftRun
from novel.writing.release import Release
from novel.writing.scenes import Scenes, authorize_writer

from . import ReviewWindow, _boundary, advance


def _plan(worker):
    while todo := worker.schedule():
        worker.execute(todo[0])
    status = worker.status()
    check(status in ("comparison", "adopted"), f"plan_{status}")
    return worker.adopt()


@dataclass(frozen=True, slots=True)
class DraftContext:
    """Reload from the adopted plan and current evidence on each chapter or restart.

    Moments and address settings follow P07 scene order (one-based context keys).
    An example factory receives the actual writing unit, or None for a single scene.
    The first scene's optional seam authority is called again by D13 and E08.
    """

    moments: tuple[int, ...] | None = None
    contexts: dict[int, dict[str, str]] = field(default_factory=dict)
    seam_authority: Callable | None = None
    examples: Callable | None = None
    history: tuple = ()


class Continuation:
    """Bindings are stable for the book. Dynamic evidence is reloaded per task."""

    def __init__(
        self,
        gateway,
        store,
        receivers,
        comparison,
        *,
        policy,
        against,
        profiles=None,
        terms=None,
        remaining_fen=None,
        drafting=None,
    ):
        self.gateway = gateway
        self.store = store
        self.service = gateway.service
        self.receivers = receivers
        self.comparison = comparison
        self.policy = policy
        self.against = against
        self.remaining_fen = remaining_fen
        self.drafting = drafting
        self.terms = terms
        self.profiles = profiles or {}
        self.replay = Replay(self.service, store)

    def _plan(self, lock, *, boundary=False):
        after = advance(self.gateway, self.store, lock.receipt_id, boundary=boundary)
        if not after.successors:
            return None
        args = self.gateway, self.store, self.receivers
        planning = dict(comparison=self.comparison, profiles=self.profiles, terms=self.terms)
        root = after.successors[0]
        row = self.service.db.read(lambda c: graph.current(c, self.service.book, root))
        if row["acceptance"] == "F02":
            # The lock keeps its original successor even after a handoff is adopted.
            # Replay follows the validated handoff and current volume receipts.
            if self.replay.resume().stage not in ("P07", "P08", "lock"):
                return None
        if row["acceptance"] == "P03.rolling":
            review_window = ReviewWindow(*args, receipt=lock.receipt_id, **planning)
            if review_window.status() != "adopted":
                fill = volume.RollingPlan(*args, receipt=lock.receipt_id, profiles=self.profiles)
                for step in fill.schedule():
                    fill.execute(step)
                _plan(review_window)
        # The ordinary loop cannot grant a terminal permit, including after a rolling refill.
        if self.replay.resume().stage == "F03":
            return None
        return _plan(chapter.ChapterPlan(*args, **planning))

    def _draft(self, s, plan):
        ctx = self.drafting(s, plan) if self.drafting is not None else DraftContext()
        count = len(plan.proposal.场次与候选材料编号)
        check(
            isinstance(ctx, DraftContext) and (ctx.moments is None or len(ctx.moments) == count),
            "scene_limits",
        )
        for index, settings in ctx.contexts.items():
            check(
                type(index) is int
                and 1 <= index <= count
                and isinstance(settings, dict)
                and set(settings) <= {"speaker", "listener", "occasion", "term"},
                "wrong_scene_context",
            )
        done = (
            self.service.db.read(lambda c: graph.current(c, s.book_id, plan.task)["state"])
            == "done"
        )
        args = self.gateway, self.store, self.receivers, s
        common = dict(
            profiles=self.profiles, history=ctx.history, seam_authority=ctx.seam_authority
        )
        if count > 1:
            scenes = Scenes(
                *args, **common, moments=ctx.moments, examples=ctx.examples, contexts=ctx.contexts
            )
            if not done:
                scenes.run()
            return scenes.release_root
        release = Release(
            *args,
            **common,
            moment=ctx.moments[0] if ctx.moments else 0,
            # Finished chapters can still need the original W04 disclosure for W01.
            examples=ctx.examples(None) if ctx.examples is not None else None,
            **ctx.contexts.get(1, {}),
        )
        if done:
            return release
        authorize_writer(release)
        draft = DraftRun(release)
        while (stage := draft.status()) != "ready":
            check(stage not in ("paused", "reconcile"), f"draft_{stage}")
            draft.execute()
        return release

    def _verify(self, release, parent, *, assembled=False):
        from novel.verify.coverage import Merge

        s = release.snapshot
        collector = Merge if assembled else extract.Extraction
        pick = collector(
            self.gateway,
            self.store,
            self.receivers["V01"],
            s,
            parent,
            profile=self.profiles.get("V01"),
        )
        audit = review.Audit(
            self.gateway,
            self.store,
            self.receivers["V02"],
            s,
            parent,
            profiles=self.profiles.get("V02"),
            semantic=self.receivers.get("V06"),
        )
        from novel.verify.reading import runner

        while True:
            resumed = runner.resume(release, audit, pick, self.against)
            if resumed is not None:
                return resumed
            comparison = self.against(s, parent)
            check(
                isinstance(comparison, overlap.Overlap) and comparison.db is self.service.db,
                "wrong_comparison",
            )
            recheck = revise.Recheck(pick, audit, comparison)
            while True:
                slot, _ = recheck.next()
                if slot == "evidence" and "V06" in self.receivers:
                    from novel.verify.semantic.handoff import investigate

                    if investigate(audit, self.receivers["V06"], profiles=self.profiles.get("V06")):
                        continue
                check(slot in ("V01", "V02", "C08"), f"review_{slot}")
                report = recheck.execute()
                if slot == "C08":
                    break
            if report.passed and audit.result().passed:
                selected = runner.run(
                    release,
                    comparison,
                    report,
                    audit,
                    pick,
                    self.against,
                    chapter_remaining_fen=self.remaining_fen(s, report.candidate.chapter)
                    if self.remaining_fen
                    else None,
                )
                if selected is not None:
                    return selected
                continue
            check(report.status in ("rewrite", "verify", "passed"), f"overlap_{report.status}")
            repair = revise.Revision(release, comparison, report)
            stage = repair.schedule()
            while stage != "verify":
                check(stage in ("W01", "V04", "assemble", "refresh"), f"revision_{stage}")
                repair.execute()
                stage = repair.status()
                if stage in ("unchanged", "invalid"):
                    stage = repair.schedule()

    def _title(self, release, candidate):
        s = release.snapshot
        title = titles.Titles(self.gateway, self.receivers, profiles=self.profiles).before_lock(
            s, candidate.version.text.sha256, self.policy(s, candidate)
        )
        while (stage := title.status()) not in ("done", "ordinal"):
            check(stage in ("input", "writer", "directory"), f"title_{stage}")
            title.execute()
        return title.result()

    def _lock(self, release, comparison, report):
        title = self._title(release, report.candidate)
        gate = Preflight(release, comparison, report, title, terms=self.terms)
        result = gate.prepare(f"续章{report.candidate.chapter}稿{report.candidate.writer}")
        check(result.request, f"preflight_{result.status}")
        return Publisher(gate).submit(result.request)

    def _next_lock(self, lock, *, boundary):
        """Advance at most one chapter from this specific, already verified lock."""
        adoption = self._plan(lock, boundary=boundary)
        if not adoption:
            return None
        s = adoption.actual
        plan = self.service.db.read(lambda c: chapter.results(c, s))
        if plan.permit:
            # Only the terminal workflow may consume a closing permit.
            return None
        check(not plan.pending, "outside_ordinary_chapter")
        release = self._draft(s, plan)
        comparison, report = self._verify(
            release, plan.task, assembled=len(plan.proposal.场次与候选材料编号) > 1
        )
        return self._lock(release, comparison, report)

    def _finish_boundary(self, lock):
        if self.service.db.read(lambda c: _boundary(c, graph.head(c, self.service.book))):
            advance(self.gateway, self.store, lock.receipt_id, boundary=True)

    def _ordinary_dispatch(self):
        from novel.delivery.prefix import latest_prefix

        row = latest_prefix(self.service.db, self.service.book)
        check(not row or row["operation"] == "prefix_resume", "not_dispatched")

    def run(self, *, through=None, boundary=False):
        if through is not None:
            number(through, 1)
        check(type(boundary) is bool, "invalid_boundary")
        state = self.replay.resume()
        check(state.receipt and not state.frames[-1].terminal, "ordinary_lock_required")
        lock = state.receipt
        while through is None or lock.actual.last_chapter < through:
            self._ordinary_dispatch()
            lock = self._next_lock(lock, boundary=boundary)
            if not lock:
                return self.replay.resume()
        if boundary and through == lock.actual.last_chapter:
            self._ordinary_dispatch()
            self._finish_boundary(lock)
        return self.replay.resume()
