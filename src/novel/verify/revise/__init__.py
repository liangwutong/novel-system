"""V02 + C08 -> one authorized replacement -> a new provisional version."""

from novel.core.material import Request
from novel.core.material.model import check
from novel.core.runtime import LogicalKey
from novel.gateway.dispatch import journal
from novel.prompts.compile.model import canonical
from novel.verify import review
from novel.workflow import graph
from novel.writing.draft import handoff

from . import assembly, patch, writer
from .rebuild import rebuild, rebuild_history
from .recheck import Recheck

__all__ = ["Revision", "Recheck", "rebuild", "rebuild_history"]


class Revision:
    def __init__(self, release, comparison, report, *, terminal=None):
        self.release = release
        self.comparison = comparison
        self.report = report
        self.terminal = terminal
        self.candidate = report.candidate
        self.db = release.db
        self.book = release.book
        self.snapshot = release.snapshot
        check(
            comparison.db is self.db
            and comparison.snapshot == self.snapshot
            and comparison.parent == self.candidate.parent,
            "wrong_revision_scope",
        )

    def _bound(self, c):
        decision = review.results(c, self.release.store, self.snapshot, self.candidate.parent)
        check(
            not c.execute(
                """SELECT 1 FROM chapter_rebuilds r JOIN chapter_plan_adoptions a
         ON a.book_id=r.book_id AND a.parent=r.original WHERE r.book_id=? AND a.next_task=?""",
                (self.book, self.candidate.parent),
            ).fetchone(),
            "superseded_chapter",
        )
        fence = self.comparison.fence if self.report.passed else self.comparison.fence_revision
        check(
            decision.status in ("passed", "revision")
            and decision.aggregate.digest == self.report.extract
            and decision.aggregate.candidate == self.candidate
            and fence(c, self.report),
            "changed_checks",
        )
        if self.terminal is None:
            return decision
        check(decision.passed and self.report.passed, "terminal_needs_pass")
        closing = self.terminal.fence(c)
        check(
            closing
            and closing.status == "revision"
            and closing.candidate == self.candidate
            and closing.ordinary == decision.digest
            and closing.overlap == self.report.digest,
            "changed_terminal",
        )
        return patch.TerminalRepair(
            decision.aggregate,
            closing.receipt,
            closing.digest,
            closing.responsibilities,
            closing.hard_targets,
        )

    def _target(self, decision):
        return patch._targets(decision, self.report)[0]

    def _basis(self):
        r = self.release
        check(
            (self.comparison.confirm if self.report.passed else self.comparison.confirm_revision)(
                self.report
            ),
            "stale_comparison",
        )

        def read(c):
            return self._bound(c), r.restore(c, self.candidate.parent)

        if "segments" in self.candidate.manifest:
            from .grouped import restore

            def scene(c):
                decision = self._bound(c)
                return decision, *restore(c, r, self.candidate, self._target(decision))

            return self.db.read(scene)
        decision, (plan, view, source, _) = self.db.read(read)
        if "selection" in self.candidate.manifest:
            return decision, view, writer.selected(r, plan, view, source, self.candidate)
        first = self.candidate.manifest["calls"][0]
        return decision, view, r._draft(plan, view, source, received=first)

    def _last(self, c):
        return c.execute(
            """SELECT p.*,w.state,w.revision,r.decision,r.revoked,r.packet,
                   h.state AS review_state,h.resume_when AS review_resume,
                   a.state AS assembly_state FROM candidate_repairs p
            JOIN tasks h ON h.book_id=p.book_id AND h.task_id=p.reviewer
            JOIN tasks a ON a.book_id=p.book_id AND a.task_id=p.assembly
            JOIN tasks w ON w.book_id=p.book_id AND w.task_id=p.writer
            LEFT JOIN send_reviews r ON r.book_id=p.book_id AND r.target_task=p.writer
               AND r.request_id='审返修'||p.reviewer
            WHERE p.book_id=? AND p.chapter=? ORDER BY p.turn DESC LIMIT 1""",
            (self.book, self.candidate.chapter),
        ).fetchone()

    def _claim(self, task):
        return self.release.service.claim(
            task, "返修", LogicalKey(f"{self.book}.task", "planning", "root", "V04", "main", task)
        )

    def _area(self, decision, view, original, turn):
        return patch.prepare(
            decision,
            self.report,
            original.scene,
            turn=turn,
            narrative=patch.narration(view),
            group=getattr(original, "group", None),
        )

    def _reserved(self, c, writer):
        """A reading trial pins its writer to the existing allowance here."""

    def schedule(self):
        last = self.db.read(self._last)
        if last and (
            not last["outcome"]
            or (last["outcome"] == "replaced" and last["prior"] == self.candidate.writer)
        ):
            return self.status()
        decision, view, original = self._basis()
        turn = 1 if not last else last["turn"] + 1
        if turn > 2:
            return "exhausted"
        area = self._area(decision, view, original, turn)
        book, chapter = self.book, self.candidate.chapter
        sid = self.snapshot.snapshot_id

        def reserve(c):
            current = self._last(c)
            if current != last:
                check(current and current["patch"] == area.digest, "repair_changed")
                return
            check(self._bound(c).digest == decision.digest, "changed_checks")
            first = c.execute(
                "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (book,)
            ).fetchone()[0]
            revision = c.execute(
                """SELECT max(coalesce(max(revision),0),?)+1 FROM writing_candidates
            WHERE book_id=? AND branch=? AND chapter=? AND scene=? AND mode='main'""",
                (
                    self.candidate.revision,
                    book,
                    self.candidate.branch,
                    chapter,
                    original.scene.number,
                ),
            ).fetchone()[0]
            graph.add(
                c,
                book,
                "planning",
                (
                    graph.Task(first, "check", sid, "审核限定返修", "W01", chapter=chapter),
                    graph.Task(
                        first + 1,
                        "write",
                        sid,
                        "定点返修",
                        "V04",
                        chapter=chapter,
                        revision=revision,
                    ),
                    graph.Task(
                        first + 2, "check", sid, "核对准改区间并重新交接", "V04", chapter=chapter
                    ),
                ),
                (graph.Edge(first + 1, first), graph.Edge(first + 2, first + 1, revision)),
            )
            c.execute(
                """INSERT INTO candidate_repairs
            (book_id,chapter,turn,prior,review,overlap,targets,patch,reviewer,writer,assembly)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    book,
                    chapter,
                    turn,
                    self.candidate.writer,
                    decision.receipt,
                    self.report.digest,
                    canonical(area.hard_targets),
                    area.digest,
                    first,
                    first + 1,
                    first + 2,
                ),
            )
            self._reserved(c, first + 1)

        self.db.write(reserve)
        return self.status()

    def _status(self, row):
        if not row or row["prior"] != self.candidate.writer:
            return "new"
        if row["outcome"]:
            return "verify" if row["outcome"] == "replaced" else row["outcome"]
        check(row["overlap"] == self.report.digest, "changed_checks")
        if "stale" in (row["state"], row["assembly_state"]):
            return "paused"
        if row["revoked"] or row["decision"] not in (None, "可发送"):
            return self._retire(row, "revision_not_approved")
        if row["state"] == "blocked" or row["assembly_state"] == "blocked":
            return "paused"
        if row["state"] == "done":
            return "assemble"
        reviewing = row["decision"] is None
        if reviewing and row["review_state"] not in ("waiting", "ready", "running", "review"):
            if row["review_state"] != "blocked" or row["review_resume"] != "repair":
                return "paused"
        latest = self.release.service.latest(row["reviewer"] if reviewing else row["writer"])
        if latest:
            if latest.state == "unknown" and journal.load(self.db, latest) is None:
                return "reconcile"
            if latest.state == "fragment":
                return self._retire(row, "incomplete_revision")
            if latest.state == "rejected" and latest.input_sha256 == row["packet"]:
                return "refresh"
        return "W01" if reviewing else "V04"

    def _retire(self, row, reason):
        """An unapproved or fragmentary mandatory write cannot become a completed dependency."""

        def stop(c):
            if self._last(c) == row:
                c.execute(
                    """UPDATE tasks SET state='stale',reason=?
                     WHERE book_id=? AND task_id IN (?,?) AND state NOT IN ('done','stale')""",
                    (reason, self.book, row["writer"], row["assembly"]),
                )

        self.db.write(stop)
        return "paused"

    def _refresh(self, c):
        """Only a confirmed nonacceptance permits changing the physical attempt."""
        row = self._last(c)
        writer = row["writer"]
        check(
            row["prior"] == self.candidate.writer
            and not row["outcome"]
            and row["decision"] == "可发送"
            and not row["revoked"]
            and row["state"] in ("ready", "waiting", "running")
            and c.execute(
                """SELECT 1 FROM task_calls WHERE book_id=? AND task_id=?
                    GROUP BY book_id,task_id HAVING min(state='rejected') AND max(input_sha256=?)""",
                (self.book, writer, row["packet"]),
            ).fetchone(),
            "unresolved_call",
        )
        self._bound(c)
        if row["state"] == "running":
            # A crash between U07.reject and U07.wait leaves the rejected owner running.
            graph.wait(c, self.book, writer, "rejected", "review")
            graph.resume(c, self.book, writer, "review")
        task = c.execute(
            "SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (self.book,)
        ).fetchone()[0]
        graph.add(
            c,
            self.book,
            "planning",
            (
                graph.Task(
                    task,
                    "check",
                    self.snapshot.snapshot_id,
                    "返修重审",
                    "W01",
                    chapter=self.candidate.chapter,
                ),
            ),
            (graph.Edge(writer, task),),
        )
        c.execute(
            """UPDATE send_reviews SET revoked=1 WHERE book_id=? AND target_task=? AND packet=?""",
            (self.book, writer, row["packet"]),
        )
        c.execute(
            "UPDATE candidate_repairs SET reviewer=? WHERE book_id=? AND writer=?",
            (task, self.book, writer),
        )

    def status(self):
        return self._status(self.db.read(self._last))

    def _prepare(self):
        row = self.db.read(self._last)
        stage = self._status(row)
        check(stage in ("W01", "V04", "assemble"), "no_revision_job")
        decision, view, original = self._basis()
        area = self._area(decision, view, original, row["turn"])
        check(area.digest == row["patch"] and decision.receipt == row["review"], "changed_patch")
        r = self.release
        req = Request(
            self.book,
            "planning",
            row["writer"],
            f"返修{row['writer']}",
            self.snapshot,
            dict(patch=area.digest, review=decision.digest, overlap=self.report.digest),
            branch=self.candidate.branch,
        )
        draft = writer.prepare(
            r,
            req,
            original,
            revision=row["revision"],
            blocks=area.blocks(),
        )
        prior = writer.history(r, original, self.candidate)
        changes = self.db.read(
            lambda c: assembly.previous(
                c,
                self.book,
                self.candidate.chapter,
                row["turn"],
                self.snapshot,
                self.candidate.branch,
            )
        )
        history = writer.chronological(r, prior, changes, row["writer"])
        if stage == "W01":
            approval = Request(
                self.book,
                "planning",
                row["reviewer"],
                f"审返修{row['reviewer']}",
                self.snapshot,
                dict(packet=draft.fingerprint),
                branch=self.candidate.branch,
            )
            job = writer.review(
                r, approval, draft, limits=view.limits, basis=view.basis, history=history
            )
        else:
            r.gateway.approval.require_packet(
                draft.job.request,
                self.candidate.chapter,
                draft.fingerprint,
                history=tuple(x.reason for x in history),
                review_request=f"审返修{row['reviewer']}",
            )
            job = draft
        return stage, row, area, job

    def job(self):
        stage, _, _, prepared = self._prepare()
        check(stage != "assemble", "no_revision_job")
        return prepared.job

    def execute(self):
        stage = self.status()
        if stage == "verify":
            return self.result()
        if stage == "refresh":
            self.db.write(self._refresh)
            return self.status()
        stage, row, area, draft = self._prepare()
        if stage == "W01":
            return draft.run(self.release.gateway, self._claim)
        if stage == "V04":
            return writer.submit(self.release, draft, self._claim)
        return assembly.commit(self, row, draft, area)

    def result(self):
        def load(c):
            current = handoff.load(c, self.release.store, self.snapshot, self.candidate.parent)
            if "selection" in current.manifest:
                self.release.restore(c, current.parent)
            row = self._last(c)
            check(
                row
                and row["outcome"] == "replaced"
                and current.writer == row["writer"]
                and row["prior"] == self.candidate.writer,
                "no_replacement",
            )
            return current

        return self.db.read(load)
