"""Ordinary first lock → E14 continuation. Only a D11 permit opens the terminal path."""

from contextvars import ContextVar

from novel.commit.preflight import Preflight
from novel.commit.publish import Publisher
from novel.core.material.model import check
from novel.delivery.check import FinalCheck
from novel.delivery.export import Export
from novel.learning.receipts import reopen_comparison
from novel.planning import chapter
from novel.planning.comparison import Comparison
from novel.verify import overlap, review, revise
from novel.verify.ending import Terminal
from novel.workflow.continue_book.run import Continuation
from novel.writing.draft import handoff

from .story_intake import ordinal

_scene_observer = ContextVar("e14_scene_observer", default=None)


class _Serial(Continuation):
    """V01 uses distinct T10 contracts during scene extraction and assembly review."""

    def __init__(self, *args, headings=None, **kw):
        super().__init__(*args, **kw)
        self.headings = headings

    def _title(self, release, candidate):
        if self.headings:
            return self.headings.chapter(release, candidate)
        return super()._title(release, candidate)

    def _draft(self, s, plan):
        if self.profiles:
            mode = "scene" if len(plan.proposal.场次与候选材料编号) > 1 else "main"
            self.profiles = dict(self.profiles, V01=self.profiles["V01", mode])
        release = super()._draft(s, plan)
        if self.headings:
            release.chapter_title_rule = self.headings.chapter_rule(s, plan.chapter)
        return release

    def _verify(self, release, parent, *, assembled=False):
        if self.profiles:
            mode = "merge" if assembled else "main"
            self.profiles = dict(self.profiles, V01=self.profiles["V01", mode])
        return super()._verify(release, parent, assembled=assembled)

    def _lock(self, release, comparison, report):
        if observer := _scene_observer.get():
            observer(release, report.candidate)
        return super()._lock(release, comparison, report)


def _terminal(run, head, plan):
    check(plan.permit and not plan.pending, "terminal_assignment_required")
    grouped = len(plan.proposal.场次与候选材料编号) > 1
    release = run._draft(head, plan)
    while True:
        comparison, report = run._verify(release, plan.task, assembled=grouped)
        title = run._title(release, report.candidate)
        terminal = Terminal(
            run.gateway,
            run.receivers["F04"],
            comparison,
            report,
            title,
            profile=run.profiles.get("F04"),
        )
        while (stage := terminal.schedule()) in ("F04", "seal", "evidence"):
            if stage == "evidence":
                terminal.supplement()
            else:
                terminal.execute()
        if stage == "passed":
            break
        check(stage == "revision", f"terminal_{stage}")
        repair = revise.Revision(release, comparison, report, terminal=terminal)
        step = repair.schedule()
        while step != "verify":
            check(step in ("W01", "V04", "assemble", "refresh"), f"terminal_revision_{step}")
            repair.execute()
            step = repair.status()
            if step in ("unchanged", "invalid"):
                step = repair.schedule()
    gate = Preflight(release, comparison, report, title, terminal=terminal, terms=run.terms)
    result = gate.prepare(f"终章{plan.chapter}稿{report.candidate.writer}")
    check(result.request, f"preflight_{result.status}")
    return Publisher(gate).submit(result.request)


def _receipts(gateway, comparison, snapshot, parent, delivery):
    """Compare actual writer cuts, including fragments and pre-revision calls."""
    book = snapshot.book_id

    def inputs(c):
        if delivery:
            # E11 also checks uncertain sends and planned material outside the final draft.
            return c.execute(
                """SELECT u.packet,m.version,m.comparison FROM learning_uses u
                JOIN task_calls t USING(book_id,task_id,attempt)
                JOIN learning_materials m USING(book_id,packet)
                WHERE u.book_id=? AND t.input_sha256=u.packet AND t.state!='rejected'
                ORDER BY u.packet,m.position""",
                (book,),
            ).fetchall()
        if not c.execute("SELECT 1 FROM learning_uses WHERE book_id=? LIMIT 1", (book,)).fetchone():
            return ()
        candidate = handoff.load(c, comparison.store, snapshot, parent)
        rows = []
        for call in candidate.manifest["calls"]:
            if call["origins"]["reading"]:
                rows.extend(
                    c.execute(
                        """SELECT packet,version,comparison FROM learning_materials
                        WHERE book_id=? AND packet=? ORDER BY position""",
                        (book, call["packet"]),
                    )
                )
        return rows

    rows = gateway.service.db.read(inputs)
    if not rows:
        return comparison.receipts
    grants = {(s.ref.version, s.ref.stamp): s.selection.grant for s in comparison.sources}
    receipts = {r.fingerprint: r for r in comparison.receipts}
    for packet, version, stamp in rows:
        grant = grants.get((version, stamp))
        if grant is None:
            raise PermissionError("missing_comparison_source")
        reading = reopen_comparison(gateway, packet, grant, comparison.checks.library)
        receipts[reading.fingerprint] = reading
    return tuple(receipts.values())


def runner(
    gateway,
    store,
    receivers,
    comparison,
    *,
    profiles=None,
    terms=None,
    remaining_fen=None,
    drafting=None,
    headings=None,
):
    """Build a resumable E14 serial runner over an existing D12 book."""
    service = gateway.service
    check(
        isinstance(comparison, Comparison)
        and comparison.store is store
        and store.owner_id == service.book,
        "comparison_required",
    )

    def against(snapshot, parent, *, delivery=False):
        return overlap.Overlap(
            service,
            store,
            snapshot,
            parent,
            comparison.checks,
            comparison.sources,
            background=comparison.background,
            receipts=_receipts(gateway, comparison, snapshot, parent, delivery),
            names=comparison.names,
            effective=review.assessed,
        )

    return _Serial(
        gateway,
        store,
        receivers,
        comparison,
        policy=lambda s, _: ordinal(s.book_id),
        against=against,
        profiles=dict(profiles or {}),
        terms=terms,
        remaining_fen=remaining_fen,
        drafting=headings.drafting(drafting) if headings else drafting,
        headings=headings,
    )


def first(gateway, store, receivers, comparison, **options):
    """Lock the ordinary opening chapter once. Never infer an ending from a test stop."""
    run = runner(gateway, store, receivers, comparison, **options)
    state = run.replay.resume()
    if state.frames:
        check(len(state.frames) == 1 and not state.frames[0].terminal, "ordinary_first_required")
        return state.receipt
    head = state.snapshot
    plan = run.service.db.read(lambda c: chapter.results(c, head))
    check(
        not plan.permit
        and not plan.pending
        and plan.chapter < plan.position.volume.book.layout.ends[-1],
        "ordinary_first_required",
    )
    release = run._draft(head, plan)
    assembled = len(plan.proposal.场次与候选材料编号) > 1
    checks, report = run._verify(release, plan.task, assembled=assembled)
    return run._lock(release, checks, report)


def finish(gateway, store, receivers, comparison, **options):
    """Consume an actual D11 permit or resume at F05 without rewriting locked chapters."""
    run = runner(gateway, store, receivers, comparison, **options)
    service = run.service
    state = run.replay.resume()
    if not state.frames or not state.frames[-1].terminal:
        head = state.snapshot
        check(head.plan, "missing_chapter_plan")
        plan = service.db.read(lambda c: chapter.results(c, head))
        _terminal(run, head, plan)
        state = run.replay.resume()
    frame = state.frames[-1]
    final = FinalCheck(
        gateway,
        receivers["F05"],
        run.against(state.snapshot, frame.request.task_id, delivery=True),
        state.snapshot,
        profile=run.profiles.get("F05"),
    )
    while (stage := final.schedule()) in ("F05", "evidence"):
        if stage == "evidence":
            final.reread()
        else:
            final.execute()
    check(stage in ("satisfied", "frozen"), f"delivery_{stage}")
    final.freeze()
    return Export(service, store).publish()
