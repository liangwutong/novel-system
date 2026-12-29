"""Plan and review one chapter; issue permission only at adoption."""

import json
from dataclasses import replace

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.planning.approval import PlanningSession
from novel.planning.book import Review
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.planning.volume.ledger import dispatch
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger, questions
from .ledger import Adopted, Candidate, results
from .materials import blocks, material, read, trial
from .protocol import Proposal, assess_review, build
from .questions import Registered

__all__ = ["ChapterPlan", "Adopted", "Candidate", "Registered", "results", "Proposal", "Review"]


def _assess(c, inputs, turns, scope, value):
    result = dict(digest=digest(value.model_dump()))
    if scope["mode"] == "main":
        g = build(c, inputs, value, scope["version"])
        outcome = trial(inputs)
        action = {"可行": "review", "无解": "infeasible", "待算": "pending"}[outcome.status]
        # A feasible draft with warnings still requires P02, including those warnings.
        return dict(
            result,
            next=action,
            origins={q.关联号: questions.origin(inputs, q.关联号) for _, _, q in value.questions()},
            records=inputs.records,
            **({"entrance": sorted(inputs.entrance)} if inputs.entrance else {}),
            graph=g.digest,
            trial=summary(outcome),
            requirements=inputs.position.requirements,
            preparations=inputs.position.preparations,
            bans=inputs.position.bans,
        ), g
    source = turns[scope["source"] - 1]
    check(source.ref == scope["proposal"], "stale_proposal")
    registered = questions.read(c, inputs.snapshot.book_id, source.version)
    questions.verify(registered, source.value)
    action, answers = assess_review(inputs, source.value, value)
    if action == "read" and scope.get("read"):
        action = "blocked"
    return dict(
        result,
        next=action,
        version=source.version,
        answers={k: x.model_dump() for k, x in answers.items()},
    ), None


def _next(turns):
    if not turns:
        return dict(mode="main")
    last = turns[-1]
    # An older P07 could stop before any review solely for non-empty warnings.
    # Reopen the accepted proposal, never a refusal or a failed trial.
    if last.decision["next"] == "review" or (
        last.scope["mode"] == "main"
        and last.decision["next"] == "blocked"
        and last.decision["trial"]["状态"] == "可行"
        and last.value.reservations()
    ):
        return dict(mode="chapter", source=len(turns), proposal=last.ref)
    if last.decision["next"] == "read":
        return dict(last.scope, read=last.value.处理范围.待查事项)


def _default_id(chapter, root, rebuild):
    return f"chap{chapter}r{root}" if rebuild else f"chap{chapter}"


def _require_unforked(c, book, root):
    check(
        not c.execute(
            "SELECT 1 FROM proposal_rounds WHERE book_id=? AND parent=?", (book, root)
        ).fetchone(),
        "proposal_pending",
    )


class ChapterPlan(PlanningSession):
    card, level, label = "P07", "chapter", "章计划"

    def _history(self, inputs):
        turns = self.db.read(lambda c: ledger.history(c, self.book, inputs.parent))
        check(not turns or turns[-1].scope["basis"] == inputs.basis, "stale_chapter")
        return turns

    def _prepare(self, row):
        check(not row["result_ref"], "chapter_finished")
        inputs = self._inputs()
        turns = self._history(inputs)
        scope = json.loads(row["scope"])
        check(inputs.parent == row["parent"] and scope["basis"] == inputs.basis, "stale_chapter")
        return self._job(row["task_id"], scope, inputs, turns), scope, inputs, turns

    def _enqueue(self, inputs, turns, scope):
        root = inputs.parent
        step = len(turns) + 1
        task, version = self.db.read(
            lambda c: c.execute(
                """SELECT (SELECT max(task_id)+1 FROM tasks WHERE book_id=?),
                   (SELECT coalesce(max(version),0)+1 FROM action_candidates WHERE book_id=?)""",
                (self.book, self.book),
            ).fetchone()
        )
        role = "P02" if scope["mode"] == "chapter" else "P07"
        scope.update(basis=inputs.basis, version=version, provider=self.receivers[role].provider)
        packet = self.gateway.prepare(self._job(task, scope, inputs, turns)).frozen.fingerprint

        def enroll(c, current):
            ledger.require_single(c, self.book, root)
            if not turns:
                _require_unforked(c, self.book, root)
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "plan",
                        current.snapshot_id,
                        f"章计划轮{step}",
                        scope["mode"],
                        parent=root,
                        chapter=inputs.position.chapter,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO chapter_plan_steps VALUES(?,?,?,?,?,?)",
                (self.book, root, step, task, canonical(scope), packet),
            )
            return Change(
                current, (RecordRef(self.book, "章方案轮", step, root),), successors=(task,)
            )

        req = Request(
            self.book, "planning", root, f"章派{root}_{step}", inputs.snapshot, dict(packet=packet)
        )
        self.gateway.committer.apply(
            "chapter_schedule", req, guard=self.service.guard(self._claim(root), req), write=enroll
        )
        return (step,)

    def _inputs(self):
        return self.db.read(lambda c: read(c, self.book, self.store))

    def _adoption(self):
        return self.db.read(
            lambda c: c.execute(
                """SELECT a.request_id,a.parent,t.snapshot_id,a.comparison,a.chapter,a.branch,
             EXISTS(SELECT 1 FROM chapter_boundaries z WHERE z.book_id=a.book_id AND z.root=a.parent) bounded
             FROM chapter_plan_adoptions a JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.parent
             WHERE a.book_id=? AND a.parent=?""",
                (self.book, dispatch(c, self.book)),
            ).fetchone()
        )

    def status(self):
        if self._adoption():
            return "adopted"
        turns = self._history(self._inputs())
        return turns[-1].decision["next"] if turns else "main"

    def _job(self, task, scope, inputs, turns):
        job = self._round(
            task,
            scope,
            inputs,
            turns,
            blocks(inputs, scope, turns, task),
            Review if scope["mode"] == "chapter" else Proposal,
        )
        if inputs.position.rebuild:
            job = replace(job, request=replace(job.request, branch="rebuild"))
        return replace(job, chapter=inputs.position.chapter)

    def schedule(self):
        if self._adoption():
            return ()
        inputs = self._inputs()
        root = inputs.parent
        self.db.read(lambda c: ledger.require_single(c, self.book, root))
        turns = self._history(inputs)
        pending = self.db.read(
            lambda c: c.execute(
                """SELECT step FROM chapter_plan_steps LEFT JOIN chapter_plan_outputs
              USING(book_id,parent,step,task_id) WHERE book_id=? AND parent=? AND result_ref IS NULL""",
                (self.book, root),
            ).fetchone()
        )
        if pending:
            return (pending[0],)
        if not turns:
            self.db.read(lambda c: _require_unforked(c, self.book, root))
        scope = _next(turns)
        if not scope:
            return ()
        # Older pending tasks are rebuilt from their frozen scope, without a new directory.
        if not archived() and scope["mode"] == "main":
            scope["later_hint"] = True
        flagged = scope["mode"] == "chapter" and turns[scope["source"] - 1].value.reservations()
        if not archived() or inputs.entrance or flagged:
            scope["chapter_index"] = True
        if inputs.entrance:
            scope["entrance"] = True
        return self._enqueue(inputs, turns, scope)

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_chapter_step")
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.parent,s.task_id,s.scope,s.packet,o.result_ref
             FROM chapter_plan_steps s LEFT JOIN chapter_plan_outputs o USING(book_id,parent,step,task_id)
             WHERE s.book_id=? AND s.step=? AND s.parent=?""",
                (self.book, step, dispatch(c, self.book)),
            ).fetchone()
        )
        check(row, "unknown_chapter_step")
        return row

    def execute(self, step):
        return self._execute(step, _assess, ledger.save)

    def trial(self):
        inputs = self._inputs()
        return self.db.read(lambda c: ledger.recover(c, inputs, approval=False))

    def candidate(self):
        inputs = self._inputs()
        return self.db.read(lambda c: ledger.recover(c, inputs, approval=True))

    def adopt(self, request_id=None):
        old = self._adoption()
        if old:
            if request_id is None:
                request_id = _default_id(
                    old["chapter"], old["parent"], old["branch"] == "rebuild" or old["bounded"]
                )
            check(request_id == old["request_id"], "already_adopted")
            req = Request(
                self.book,
                "planning",
                old["parent"],
                request_id,
                self.gateway.committer.snapshot(old["snapshot_id"]),
                json.loads(old["comparison"])["approval"],
            )
            saved = self.gateway.committer.lookup("adopt_chapter", req)
            check(saved, "missing_approval")
            return saved
        inputs = self._inputs()
        if request_id is None:
            request_id = _default_id(
                inputs.position.chapter,
                inputs.parent,
                inputs.position.rebuild or inputs.position.boundary,
            )
        selected = self.db.read(lambda c: ledger.recover(c, inputs, approval=True))
        return self._approve(inputs, selected, request_id, material(selected, inputs), ledger.adopt)
