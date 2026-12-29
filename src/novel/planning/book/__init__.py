"""D09. P01 plans privately. P02 independently checks. C08 gates atomic adoption."""

import json

from novel.book import STORY_UNIT
from novel.book.reindex import collect, reindex
from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.outline import indexed
from novel.planning import actions
from novel.planning.approval import PlanningSession
from novel.prompts.compile import CompileError
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger
from .ledger import Adopted, Candidate, history, results
from .materials import blocks, digest, material, read
from .protocol import Proposal, Review, check_review, coverage, expand_review, revision, trial

__all__ = ["BookPlan", "Adopted", "Candidate", "results", "Proposal", "Review", "check_review"]


def _future_only(turn):
    """A first draft may restate future outcomes as conditions that cannot be proved yet."""
    if turn.scope["mode"] not in ("main", "merge") or turn.decision["next"] != "pending":
        return False
    result = turn.decision["trial"]
    if result["待查"] or not result["联合"]:
        return False
    return all(tag.startswith("使用条件:") for tag in result["联合"]) and all(
        dep.引用.startswith("结果:")
        for action in turn.value.actions()
        for route in action.前提
        for dep in route
        if dep.条件 != "无"
    )


def _next(inputs, turns):
    if not turns:
        return {"mode": "main"}
    last = turns[-1]
    action = last.decision["next"]
    if action == "batch":
        index = last.scope["group"] + 1
        if index < len(inputs.groups):
            return inputs.group(index)
        return {"mode": "merge"}
    if _future_only(last):
        return dict(mode="book", source=len(turns), proposal=last.ref, diagnose=True)
    if action == "review":
        return dict(mode="book", source=len(turns), proposal=last.ref)
    if action == "read":
        scope = dict(last.scope, read=last.value.处理范围.待查事项)
        # A supplementary read is its own planning step, never a second child.
        scope.pop("review_parent", None)
        scope.pop("prior_packet", None)
        return scope
    if action == "replan":
        return dict(mode="replan", source=last.scope["source"])


def _assess(c, inputs, turns, scope, value):
    data = dict(digest=digest(value.model_dump()))
    mode = scope["mode"]
    if mode == "batch":
        coverage(
            value, [n for n in inputs.required if n in scope["ids"]], inputs.records, inputs.proof
        )
        return dict(data, next="batch"), None
    if mode == "book":
        previous = turns[scope["source"] - 1]
        check(previous.ref == scope["proposal"], "stale_proposal")
        action = check_review(previous.value, value, inputs.records)
        # A diagnostic review cannot approve a pending solver result, even after a reread.
        if previous.decision["next"] == "pending" and action == "comparison":
            action = "blocked"
        if (action == "read" and scope.get("read")) or (
            action == "replan" and previous.scope["mode"] == "replan"
        ):
            action = "blocked"
        return dict(data, next=action), None
    # E12 exports one volume. Apply the constraint to new whole proposals,
    # without changing the recovery of prior adoptions or partial batches.
    if inputs.narrative.get("form") == STORY_UNIT:
        check(len(value.分卷草案) == 1, "single_unit_required")
    if mode == "replan":
        previous = turns[scope["source"] - 1]
        revision(previous.value, turns[-1].value, value, future=_future_only(previous))
        if _future_only(previous):
            # Never solve a future prerequisite by silently dropping or redirecting its edge.
            for before, after in zip(previous.value.actions(), value.actions(), strict=True):
                check(
                    [[d.引用 for d in group] for group in before.前提]
                    == [[d.引用 for d in group] for group in after.前提],
                    "lost_prerequisite",
                )
    g = actions.build(c, inputs.snapshot, scope["version"], value.actions())
    result = trial(value, g, inputs)
    action = {"可行": "review", "无解": "infeasible", "待算": "pending"}[result.status]
    return dict(data, next=action, trial=ledger.summary(result)), g


class BookPlan(PlanningSession):
    level, card, label = "book", "P01", "全书"

    def _inputs(self):
        inputs = self.db.read(lambda c: read(c, self.book, self.store))
        check(self.gateway.committer.current() == inputs.snapshot, "stale_opening")
        return inputs

    def _job(self, task, scope, inputs, turns):
        model = Review if scope["mode"] == "book" else Proposal
        job = self._round(task, scope, inputs, turns, blocks(inputs, scope, turns), model)
        return indexed(job, job) if scope.get("indexed") else job

    def status(self):
        if self._adoption():
            return "adopted"
        turns = self.db.read(lambda c: history(c, self.book))
        return turns[-1].decision["next"] if turns else "main"

    def schedule(self):
        if self._adoption():
            return ()
        pending = self.db.read(
            lambda c: tuple(
                r[0]
                for r in c.execute(
                    """SELECT step FROM book_plan_steps LEFT JOIN book_plan_outputs USING(book_id,step)
              WHERE book_id=? AND result_ref IS NULL ORDER BY step""",
                    (self.book,),
                )
            )
        )
        if pending:
            return pending
        inputs = self._inputs()
        turns = self.db.read(lambda c: history(c, self.book))
        check(not turns or turns[-1].scope["basis"] == inputs.basis, "stale_opening")
        if turns and "review_parent" in turns[-1].scope:
            collect(self, turns[-1], root=inputs.parent)
        scope = _next(inputs, turns)
        if not scope:
            return ()
        step = len(turns) + 1
        task, version = self.db.read(
            lambda c: c.execute(
                """SELECT (SELECT max(task_id)+1 FROM tasks WHERE book_id=?),
                   (SELECT coalesce(max(version),0)+1 FROM action_candidates WHERE book_id=?)""",
                (self.book, self.book),
            ).fetchone()
        )

        def freeze(part):
            role = "P02" if part["mode"] == "book" else "P01"
            part.update(basis=inputs.basis, provider=self.receivers[role].provider, version=version)
            if part["mode"] in ("main", "book") and "doubt" not in part:
                part["indexed"] = True
            return self.gateway.prepare(self._job(task, part, inputs, turns)).frozen.fingerprint

        try:
            packet = freeze(scope)
        except CompileError as exc:
            if turns or str(exc) != "split_required" or len(inputs.groups) < 2:
                raise
            scope = inputs.group(0)
            packet = freeze(scope)

        def enroll(c, current):
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "plan",
                        current.snapshot_id,
                        f"全书轮{step}",
                        scope["mode"],
                        parent=inputs.parent,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO book_plan_steps VALUES(?,?,?,?,?,?)",
                (self.book, step, current.memory, task, canonical(scope), packet),
            )
            return Change(current, (RecordRef(self.book, "全书轮", step, 1),), successors=(task,))

        req = Request(
            self.book,
            "planning",
            inputs.parent,
            f"全书派{step}",
            inputs.snapshot,
            dict(packet=packet),
        )
        self.gateway.committer.apply(
            "book_schedule",
            req,
            guard=self.service.guard(self._claim(inputs.parent), req),
            write=enroll,
        )
        return (step,)

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_plan_step")
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.task_id,s.scope,s.packet,o.result_ref
             FROM book_plan_steps s LEFT JOIN book_plan_outputs o USING(book_id,step,task_id)
             WHERE s.book_id=? AND s.step=?""",
                (self.book, step),
            ).fetchone()
        )
        check(row is not None, "unknown_plan_step")
        return row

    def _prepare(self, row):
        check(not row["result_ref"], "plan_finished")
        scope = json.loads(row["scope"])
        inputs = self._inputs()
        check(inputs.basis == scope["basis"], "stale_opening")
        turns = self.db.read(lambda c: history(c, self.book))
        return self._job(row["task_id"], scope, inputs, turns), scope, inputs, turns

    def execute(self, step):
        row = self._lookup(step)
        scope = json.loads(row["scope"])
        if (
            not row["result_ref"]
            and scope.get("diagnose")
            and "indexed" not in scope
            and "read" not in scope
        ):
            last = self.service.latest(row["task_id"])
            if (
                last
                and last.attempt == 2
                and last.state == "complete"
                and (reply := journal.load(self.db, last))
                and reply.status == "schema_error"
            ):
                job, scope, inputs, turns = self._prepare(row)
                check(
                    scope
                    == dict(
                        _next(inputs, turns),
                        basis=inputs.basis,
                        version=scope["version"],
                        provider=self.receivers["P02"].provider,
                    ),
                    "stale_proposal",
                )
                reindex(self, step, job, row["packet"], scope, inputs, turns)
        return self._execute(step, _assess, ledger.save, project=expand_review)

    def _adoption(self):
        return self.db.read(
            lambda c: c.execute(
                """SELECT a.request_id,a.comparison,m.plan_task,m.snapshot_id FROM book_plan_adoptions a
                    JOIN book_plan_steps s ON s.book_id=a.book_id AND s.step=a.proposal
                    JOIN memory_publications m ON m.book_id=s.book_id AND m.revision=s.opening
                    WHERE a.book_id=? ORDER BY a.version LIMIT 1""",
                (self.book,),
            ).fetchone()
        )

    def trial(self):
        """The latest complete P01 trial, including missing evidence or coupled constraints."""
        inputs = self._inputs()

        def recover(c):
            turns = history(c, self.book)
            turn = next((t for t in reversed(turns) if t.version), None)
            check(turn and turn.scope["basis"] == inputs.basis, "missing_plan_trial")
            g = actions.load(c, inputs.snapshot, turn.version)
            result = trial(turn.value, g, inputs)
            check(result.problem.fingerprint == turn.decision["trial"]["摘要"], "stale_trial")
            return result

        return self.db.read(recover)

    def candidate(self):
        inputs = self._inputs()
        return self.db.read(lambda c: ledger.candidate(c, inputs))

    def adopt(self, request_id="book1"):
        old = self._adoption()
        if old:
            check(request_id == old["request_id"], "already_adopted")
            snapshot = self.gateway.committer.snapshot(old["snapshot_id"])
            payload = json.loads(old["comparison"])["approval"]
            req = Request(self.book, "planning", old["plan_task"], request_id, snapshot, payload)
            saved = self.gateway.committer.lookup("adopt_book", req)
            check(saved, "missing_approval")
            return saved
        inputs = self._inputs()
        selected = self.db.read(lambda c: ledger.candidate(c, inputs))
        return self._approve(inputs, selected, request_id, material(selected, inputs), ledger.adopt)
