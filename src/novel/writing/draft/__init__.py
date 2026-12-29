"""D14. One approved opening scene, one optional replacement, one provisional chapter."""

from dataclasses import dataclass
from datetime import timedelta
from sqlite3 import Row

from novel.core.material.model import check
from novel.gateway.approval import Review
from novel.gateway.budget import Wait
from novel.gateway.dispatch import DispatchError, journal
from novel.workflow import graph
from novel.writing import receive

from . import retry


@dataclass(frozen=True, slots=True, repr=False)
class _Next:
    status: str
    original: receive.Draft | None = None
    target: receive.Draft | None = None
    kept: str = ""
    review: Review | None = None
    repeat: Row | None = None


class DraftRun:
    def __init__(self, release):
        self.release = release
        self.service = release.service
        self.db = release.db
        self.book = release.book

    def _parent(self, c):
        row = c.execute(
            "SELECT parent FROM candidate_handoffs WHERE book_id=? AND snapshot_id=?",
            (self.book, self.release.snapshot.snapshot_id),
        ).fetchone()
        return row[0] if row else None

    def result(self):
        def read(c):
            parent = self._parent(c)
            check(parent, "missing_handoff")
            from .handoff import load

            return load(c, self.release.store, self.release.snapshot, parent)

        return self.db.read(read)

    def _next(self):
        if self.db.read(self._parent):
            return _Next("ready")
        r = self.release
        plan, view, row, _ = r._state()
        check(r._status(row) == "W04", "unapproved_scene")
        from .handoff import check_questions

        original = r._draft(plan, view, row)
        self.db.read(lambda c: check_questions(c, r, plan, row, original))
        if original.job.external and getattr(r, "resolution", None) is None:
            check(r.examples and row["example_status"] == "chosen", "not_direct")
        check(not original.job.tools and not original.scene.trial, "not_direct")
        more = self.db.read(lambda c: retry.lookup(c, self.book, row["writer"]))
        if more:
            if more["revoked"] or more["decision"] in ("需改写", "需补证"):
                return _Next("paused")
            target, kept = retry.replacement(r, plan, view, original, more)
            if not more["decision"]:
                return _Next("W01", review=retry.review(r, plan, view, original, more, target))
        else:
            target, kept = original, ""
        i = target.job.request.task_id
        call = self.service.latest(i)
        state = self.db.read(lambda c: graph.current(c, self.book, i))
        if call is None or call.state == "rejected":
            try:
                r.gateway.approval.require(target.job, r.writing.prepare(target.job))
            except DispatchError as exc:
                if str(exc) == "history_changed" or (call and str(exc) == "missing_approval"):
                    return _Next("refresh", repeat=more)
                raise
        else:
            check(call.input_sha256 == target.fingerprint, "changed_call")
            if call.state in ("complete", "fragment"):
                saved = journal.load(self.db, call)
                check(saved and saved.key == target.scene.key, "wrong_reply")
                if not saved.result.usage and self.service.runtime.scope.space != "replay":
                    return _Next("reconcile")
                if saved.status in retry.CONTENT_FAILURES:
                    return _Next("paused" if more else "retry", original)
                if saved.status != "accepted":
                    return _Next(
                        "reconcile"
                        if saved.status in ("invalid_usage", "missing_usage")
                        else "paused"
                    )
                if state["state"] == "done":
                    return _Next("handoff", original, target, kept)
            elif call.state == "unknown" and not journal.load(self.db, call):
                return _Next("reconcile")
        return _Next("W04", original, target, kept)

    def status(self):
        return self._next().status

    def job(self):
        step = self._next()
        check(step.status in ("W01", "W04"), "no_draft_job")
        return (step.review if step.review else step.target).job

    def _claim(self, task):
        from novel.core.runtime import LogicalKey

        return self.service.claim(
            task, "draft", LogicalKey(f"{self.book}.task", "planning", "root", "W04", "main", task)
        )

    def execute(self):
        r = self.release
        step = self._next()
        if step.status == "ready":
            return self.result()
        if step.status == "refresh":
            return retry.refresh(r, step.repeat) if step.repeat else r.refresh()
        if step.status == "W01":
            return step.review.run(r.gateway, self._claim)
        if step.status == "W04":
            if step.target.job.external:
                r.examples.ready(step.target)
            lease = self._claim(step.target.job.request.task_id)
            try:
                with self.service.heartbeat(lease):
                    step.target.submit(r.writing, lease)
            except Wait as delay:
                self.service.wait(
                    lease,
                    str(delay),
                    self.service.runtime.clock.utc_now() + timedelta(seconds=delay.seconds),
                )
                raise
            except DispatchError as err:
                if str(err) not in retry.CONTENT_FAILURES:
                    raise
                failure = self._next()
                if failure.status in ("paused", "reconcile"):
                    return None
                check(failure.status == "retry", "unexpected_failure")
                return retry.schedule(r, step.original)
        elif step.status == "retry":
            return retry.schedule(r, step.original)
        else:
            check(step.status == "handoff", "draft_not_ready")
        from .handoff import publish

        return publish(r, step.original, step.target, step.kept)
