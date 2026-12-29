"""E14 handoff. A restarted trial never enters the mandatory revision allowance again."""

from novel.core.material.model import check
from novel.verify import revise

from . import Reading, ledger


def resume(release, audit, pick, against):
    s = release.snapshot
    row = release.db.read(lambda c: ledger.record(c, release.book, s.last_chapter + 1))
    if not row or row["status"] != "verify":
        return None
    comparison = against(s, pick.parent)
    fresh = revise.Recheck(pick, audit, comparison)
    while True:
        slot, _ = fresh.next()
        if slot in ("evidence", "disputed", "blocked"):
            ledger.retire_unresolved(release, pick.parent)
            return None
        check(slot in ("V01", "V02", "C08"), "reading_needs_evidence")
        report = fresh.execute()
        if slot == "C08":
            break
    decision = ledger.settle(release, comparison, report)
    # Re-enter E14's usual gates on the restored original. Do not reuse the trial report.
    return (comparison, report) if decision == "adopted" else None


def run(release, comparison, report, audit, pick, against, *, chapter_remaining_fen=None):
    worker = Reading(release, comparison, report, chapter_remaining_fen=chapter_remaining_fen)
    while (stage := worker.schedule()) in ("W01", "W06", "V04", "W05", "assemble", "refresh"):
        worker.execute()
    if stage == "verify":
        return resume(release, audit, pick, against)
    if stage == "recheck":
        # A fresh V02 verdict may require mandatory repair. E14 owns that path.
        if not release.db.read(
            lambda c: ledger.fence(c, release.store, release.snapshot, report.candidate)
        ):
            audit.recheck_reading()
            return None
    else:
        check(stage in ("original", "adopted", "retired"), f"reading_{stage}")
    check(comparison.confirm(report), "stale_comparison")
    return comparison, report
