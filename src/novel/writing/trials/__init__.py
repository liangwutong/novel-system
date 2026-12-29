"""J07. Execute two independently approved manuscripts. No choice or chapter is published here."""

from dataclasses import asdict, dataclass, field
from datetime import timedelta

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.core.runtime import LogicalKey
from novel.gateway.budget import Wait
from novel.gateway.dispatch import DispatchError, journal
from novel.planning.chapter.materials import Inputs
from novel.planning.trial import Permit, Trials
from novel.prompts import RoundKey
from novel.workflow import graph
from novel.writing.draft.retry import CONTENT_FAILURES
from novel.writing.release import Release

from . import projection
from .screen import Report, Screen


@dataclass(frozen=True, repr=False)
class Branch:
    inputs: Inputs
    permit: Permit
    root: int

    def project(self, c, release, task):
        return projection.project(
            c,
            release.store,
            release.snapshot,
            self.inputs,
            self.permit,
            self.root,
            task,
            release.moment,
            release.context,
        )


@dataclass(frozen=True)
class Entry:
    branch: str
    packet: str
    text: str = field(repr=False)
    report: Report = field(repr=False)


@dataclass(frozen=True)
class _Discard:
    branch: str
    packet: str
    ref: str


@dataclass(frozen=True)
class Result:
    status: str
    entries: tuple[Entry, ...]
    digest: str
    reason: str = ""

    @property
    def eligible(self):
        if self.status not in ("single", "compare"):
            return ()
        return tuple(e for e in self.entries if e.report.status == "clear")


class TrialRun:
    """A fresh session for each W04. Only accepted trial receipts can be consumed again."""

    def __init__(
        self,
        trials: Trials,
        gateway,
        receivers,
        *,
        profiles=None,
        moment=0,
        context=None,
        examples=None,
        history=(),
    ):
        self.trials = trials
        self.flow = f = trials.flow
        check(gateway.service is f.s, "wrong_trial_book")
        self.gateway = gateway
        self.writer = gateway.writer_gateway or gateway
        self.receivers = receivers
        self.profiles = profiles or {}
        self.moment, self.context = moment, context or {}
        self.examples = examples or {}
        self.history = tuple(history)

    def _yield_root(self, c):
        # Isolated writer tasks cannot be ancestors of a plan. Return this dispatch
        # lease in the same transaction, as for an independently filed P07.
        f = self.flow
        graph.wait(c, f.b, f.root, "trial_filed", "trial_review")
        graph.resume(c, f.b, f.root, "trial_review")

    def _rows(self, c):
        return c.execute(
            "SELECT * FROM trial_writes WHERE book_id=? AND parent=? ORDER BY root", self.flow.key
        ).fetchall()

    def _prepare(self):
        pair = self.trials.review()
        check(pair.status == "ready" and len(pair.branches) == 2, "trial_unavailable")
        check(not (self.examples and pair.frozen), "frozen_trial")
        check(set(self.examples) <= {pair.branches[1].alias}, "wrong_trial_branch")
        check(
            set(self.context) <= {"speaker", "listener", "occasion", "term"}, "wrong_trial_context"
        )
        f = self.flow
        key = RoundKey("W04", "trial")
        route = self.writer.route_for(key, self.profiles.get(key))
        pin = fingerprint(
            [
                f.snap.snapshot_id,
                pair.stop,
                pair.frozen,
                [x.approval for x in pair.branches],
                self.moment,
                self.context,
                asdict(route),
                [asdict(self.receivers[k]) for k in ("W04", "P08", "W01", "V02")],
                sorted(self.examples),
                [asdict(b) for b in self.history],
            ]
        )
        rows = f.db.read(self._rows)
        if not rows:
            start = f.next_task()
            roots = tuple(
                graph.Task(
                    start + i,
                    "prepare",
                    f.snap.snapshot_id,
                    "试写公开",
                    "P08",
                    chapter=f.inputs.position.chapter,
                )
                for i in range(2)
            )

            def create(c):
                self._yield_root(c)
                for task, p in zip(roots, pair.branches, strict=True):
                    c.execute(
                        "INSERT INTO trial_writes VALUES(?,?,?,?,?,?,NULL)",
                        (*f.key, p.branch, task.id, p.approval, pin),
                    )

            f.add("试写派发", roots, pin, create)
            rows = f.db.read(self._rows)
        releases = []
        for row, p in zip(rows, pair.branches, strict=True):
            check(
                (row["branch"], row["approval"], row["context"]) == (p.branch, p.approval, pin),
                "trial_changed",
            )
            branch = Branch(f.inputs, p, row["root"])
            release = Release(
                self.gateway,
                f.plan.store,
                self.receivers,
                f.snap,
                moment=self.moment,
                trial=branch,
                profiles=self.profiles,
                allow_questions=True,
                examples=self.examples.get(p.alias),
                history=self.history,
                **self.context,
            )
            releases.append(release)
        # Do not send the first version if the other one already lacks a necessary permission.
        views = [r._state()[1] for r in releases]
        check(
            all(
                (v.start, v.stop, v.viewpoint, v.minimum, v.maximum)
                == (
                    views[0].start,
                    pair.stop,
                    views[0].viewpoint,
                    views[0].minimum,
                    views[0].maximum,
                )
                for v in views
            ),
            "unequal_trial_range",
        )
        return pair, releases, rows

    def _claim(self, n):
        f = self.flow
        return f.s.claim(
            n, "trial", LogicalKey(f"{f.b}.task", "planning", "root", "W04", "trial", n)
        )

    def _discard(self, draft, call, saved):
        """Retire only a confirmed content failure. Unknown work must remain pending."""
        f = self.flow
        if (
            call.state not in ("complete", "fragment")
            or not saved
            or saved.status in ("invalid_usage", "missing_usage")
            or (not saved.result.usage and f.s.runtime.scope.space != "replay")
        ):
            raise DispatchError("reconcile")
        check(
            call.input_sha256 == draft.fingerprint
            and saved.key == draft.scene.key
            and saved.result_ref == call.result_ref
            and saved.status in CONTENT_FAILURES,
            "unresolved_trial",
        )

        def finish(c):
            row = graph.current(c, f.b, call.task_id)
            check(row["kind"] == "trial" and graph.head(c, f.b) == f.snap, "trial_changed")
            if row["state"] == "done":
                check(row["outcome"] == "empty", "trial_changed")
            else:
                graph.skip(c, f.b, call.task_id, "empty")

        f.db.write(finish)
        return _Discard(draft.job.request.branch, draft.fingerprint, saved.result_ref)

    def _write(self, r):
        f = self.flow
        while (state := r.status()) != "W04":
            if state == "refresh":
                r.refresh()
            elif state == "withdraw" and r.examples:
                r.examples.withdraw(r)
            elif state in ("P08", "learning", "L05", "W01"):
                r.execute()
            else:
                return None
        draft = r.draft()
        job = draft.job
        task = job.request.task_id
        check(job.schema.key == RoundKey("W04", "trial") and not job.tools, "invalid_trial")
        if job.external:
            r.examples.ready(draft)
        current = f.db.read(lambda c: graph.current(c, f.b, task))
        if current["state"] == "done" and current["outcome"] == "value":
            # Ordinary dispatch resolves an existing U05 receipt before it needs a lease.
            receipt = draft.submit(self.writer, None)
        else:
            previous = f.s.latest(task)
            if previous and previous.state != "rejected":
                check(previous.input_sha256 == draft.fingerprint, "changed_trial_packet")
                saved = journal.load(f.db, previous)
                if not saved or saved.status != "accepted":
                    return self._discard(draft, previous, saved)
            lease = self._claim(task)
            try:
                with f.s.heartbeat(lease):
                    receipt = draft.submit(self.writer, lease)
            except Wait as delay:
                f.s.wait(
                    lease,
                    str(delay),
                    f.s.runtime.clock.utc_now() + timedelta(seconds=delay.seconds),
                )
                raise
            except DispatchError as err:
                if str(err) not in CONTENT_FAILURES:
                    raise
                call = f.s.latest(task)
                return self._discard(draft, call, journal.load(f.db, call))
        text = draft.read_trial(self.writer, receipt)
        return draft, text

    def _current(self, pair):
        fresh = self.trials.review()
        return (
            fresh.status == "ready"
            and fresh.stop == pair.stop
            and fresh.frozen == pair.frozen
            and [p.approval for p in fresh.branches] == [p.approval for p in pair.branches]
        )

    def _one(self, pair, r, row):
        f = self.flow
        check(self._current(pair), "trial_changed")
        result = self._write(r)
        if not result or isinstance(result, _Discard):
            return result
        draft, text = result
        permit = r.trial.permit
        screen = Screen(
            self.gateway,
            r.store,
            self.receivers["V02"],
            f.plan.comparison,
            profile=self.profiles.get(RoundKey("V02", "trial")),
            claim=f.plan._claim,
        )
        inputs = (permit, pair.stop, draft, text)
        task = row["probe"]
        report = screen.run(*inputs, task=task)
        if report.status == "review":
            n = f.next_task()
            packet = self.gateway.prepare(screen.job(*inputs, n))

            def register(c):
                check(report.fence(c), "trial_changed")
                self._yield_root(c)
                updated = c.execute(
                    "UPDATE trial_writes SET probe=? WHERE book_id=? AND root=? AND probe IS NULL",
                    (n, f.b, row["root"]),
                )
                check(updated.rowcount == 1, "trial_changed")

            f.add(
                "试核" + permit.alias,
                (
                    graph.Task(
                        n, "check", f.snap.snapshot_id, "核试稿", "V02", chapter=draft.scene.chapter
                    ),
                ),
                packet.frozen.fingerprint,
                register,
            )
            report = screen.run(*inputs, task=n)
        return Entry(permit.branch, draft.fingerprint, text, report)

    def step(self) -> Entry | _Discard | None:
        """Advance through the next unwritten branch, including the checks on earlier work."""
        pair, releases, rows = self._prepare()
        for r, row in zip(releases, rows, strict=True):
            current = r._state()[2]
            written = (
                current
                and current["writer"]
                and self.flow.db.read(
                    lambda c, task=current["writer"]: (
                        graph.current(c, self.flow.b, task)["state"] == "done"
                    )
                )
            )
            result = self._one(pair, r, row)
            if (
                not written
                or not result
                or (isinstance(result, Entry) and result.report.status == "pending")
            ):
                return result
        return result

    def run(self) -> Result:
        pair, releases, rows = self._prepare()
        entries, manifest = [], []
        for r, row in zip(releases, rows, strict=True):
            try:
                entry = self._one(pair, r, row)
            except DispatchError as fault:
                if str(fault) != "reconcile":
                    raise
                return Result("pending", tuple(entries), "", "reconcile")
            if not entry:
                return Result("recheck", tuple(entries), "", "incomplete_branch")
            if isinstance(entry, _Discard):
                manifest.append((entry.branch, entry.packet, entry.ref))
                continue
            entries.append(entry)
            manifest.append((entry.branch, entry.packet, entry.report.digest))
            if entry.report.status == "pending":
                return Result("pending", tuple(entries), "", entry.report.reason)
        check(
            self._current(pair)
            and self.flow.db.read(lambda c: all(e.report.fence(c) for e in entries)),
            "trial_changed",
        )
        count = sum(x.report.status == "clear" for x in entries)
        digest = fingerprint(manifest)
        return Result(("recheck", "single", "compare")[count], tuple(entries), digest)
