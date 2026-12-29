"""Single-volume story unit. Only a D12 permit can authorize the terminal workflow."""

from novel.book import STORY_UNIT
from novel.bootstrap.flash import require
from novel.delivery.export import Export
from novel.delivery.prefix import latest_prefix
from novel.planning import book, chapter, ending
from novel.planning.scale import read_spec
from novel.workflow import graph

from . import story_chapter as entry
from .story_draft import _terminal, finish, runner
from .story_intake import _adopt, _advance


def _prepare(args, options):
    run = runner(*args, **options)
    state = run.replay.resume()
    if state.stage in ("impact", "P03.rolling"):
        # The last slot requires the boundary-aware D07 check, even in a single volume.
        run._plan(state.receipt, boundary=True)
        state = run.replay.resume()
    if state.stage == "F03":
        closing = ending.Closing(*args[:3], profiles=run.profiles)
        _advance(closing)
        if closing.status() != "P07":
            return closing.status()
        state = run.replay.resume()
    if state.stage == "P07":
        _adopt(chapter.ChapterPlan(*args[:3], comparison=run.comparison, profiles=run.profiles))
    return None


def finish_unit(
    cfg, meter, service, store, original, *, send, permit, replay, study=None, comparison=None
):
    """Advance up to one terminal chapter, then rebind to its locked F05 snapshot."""
    source, pin, start = original
    db, key = service.db, service.book

    def initial(c):
        require(
            start == graph.head(c, key)
            and start.plan >= 3
            and read_spec(c, key).get("form") == STORY_UNIT
            and len(book.results(c, start).layout.ends) == 1,
            "single_unit_required",
        )
        pages, info = entry._read(c, store, start, unit=True)
        if not send and info["next_role"] == "export":
            # Status reads must not reconstruct files or confuse an F05 freeze with export.
            issued = c.execute(
                """SELECT e.version,r.receipt_id FROM delivery_exports e
                   JOIN receipts r USING(book_id,operation,request_id)
                   WHERE e.book_id=? AND r.actual=?""",
                (key, start.snapshot_id),
            ).fetchone()
            if issued:
                info.update(stage="E12", version=issued[0], receipt=str(issued[1]))
        return pages, info

    def current():
        def read(c):
            head = graph.head(c, key)
            require(
                head.commission == start.commission
                and start.last_chapter <= head.last_chapter <= start.last_chapter + 1,
                "changed_commission",
            )
            return head, *entry._read(c, store, head, unit=True)

        return db.read(read)

    def bind(stage):
        return entry._session(
            cfg,
            meter,
            service,
            store,
            (source, pin, head),
            pages,
            permit,
            replay,
            study,
            comparison,
            stage=stage,
        )

    head = start
    pages, info = db.read(initial)
    if not send and info["stage"] == "E12":
        return info
    if not send or "blocked" in info:
        return dict(info, stage="E12_pending")
    prefix = latest_prefix(db, key)
    require(not prefix or prefix["operation"] == "prefix_resume", "not_dispatched")
    if info["next_role"] in ("impact", "P03.rolling", "F03", "P07"):
        with bind("unit_plan") as (args, options):
            stopped = _prepare(args, options)
        head, pages, info = current()
        if stopped or "blocked" in info:
            return dict(info, stage="E12_pending", blocked=stopped or info["blocked"])
    if not info["terminal"]:
        require(info["next_role"] in ("P08", "lock"), "terminal_assignment_required")
        plan = db.read(lambda c: chapter.results(c, head))
        if not plan.permit:
            return dict(info, stage="E12_pending")
        db.read(lambda c: ending.active(c, head, plan.permit))
        with bind("F04") as (args, options):
            _terminal(runner(*args, **options), head, plan)
        head, pages, info = current()
    require(info["terminal"] and info["next_role"] in ("F05", "export"), "terminal_lock_required")
    if info["next_role"] == "export":
        result = Export(service, store).publish()
    else:
        with bind("F05") as (args, options):
            result = finish(*args, **options)
    return dict(
        stage="E12",
        locked=head.last_chapter,
        terminal=True,
        next_role="export",
        directory=str(result.directory),
        version=result.version,
        receipt=result.receipt,
    )
