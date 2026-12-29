"""D10. Approve one P03 volume window, then expose just the next chapter."""

import json

from novel.core.material import RecordRef, Request
from novel.core.material.model import check
from novel.planning.approval import PlanningSession
from novel.planning.book import Review, check_review
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived
from novel.storage.commit import Change
from novel.workflow import graph

from . import ledger, rolling
from .constraints import build, review_plan, trial
from .ledger import Adopted, Candidate, Position, next_chapter, results
from .materials import Inputs, blocks, fence, material, read
from .protocol import Proposal, local_conditions, restatement, revise, window
from .rolling import Filled, Slide, roll

__all__ = [
    "VolumePlan",
    "NextVolume",
    "RollingPlan",
    "Filled",
    "Slide",
    "roll",
    "Proposal",
    "window",
    "Position",
    "Adopted",
    "Candidate",
    "next_chapter",
    "results",
]


def _assess(c, inputs, turns, scope, value):
    result = dict(digest=digest(value.model_dump()))
    if scope["mode"] == "volume":
        previous = turns[scope["source"] - 1]
        check(previous.ref == scope["proposal"], "stale_proposal")
        check(value.处理范围.适用范围 == f"第{inputs.index}卷", "wrong_review_scope")
        action = check_review(review_plan(inputs, previous.value), value, inputs.opening.records)
        if previous.scope.get("restate") and action == "comparison":
            restatement(turns[previous.scope["source"] - 1], previous.value, value)
        if (
            action == "read"
            and scope.get("read")
            or action == "replan"
            and previous.scope["mode"] == "replan"
        ):
            action = "blocked"
        return dict(result, next=action), None
    if scope["mode"] == "replan":
        parent = turns[scope["source"] - 1]
        if scope.get("restate"):
            restatement(parent, value)
        else:
            old = parent.value
            revise(old, turns[-1].value, value, review_plan(inputs, old).要求落实表)
    g = build(c, inputs, value, scope["version"])
    outcome = trial(inputs, value, g)
    action = {"可行": "review", "无解": "infeasible", "待算": "pending"}[outcome.status]
    return dict(result, next=action, trial=summary(outcome)), g


def _next(turns):
    if not turns:
        return dict(mode="main")
    last = turns[-1]
    action = last.decision["next"]
    if local_conditions(last):
        return dict(mode="replan", source=len(turns), restate=True)
    if action == "review":
        return dict(mode="volume", source=len(turns), proposal=last.ref)
    if action == "read":
        return dict(last.scope, read=last.value.处理范围.待查事项)
    if action == "replan":
        return dict(mode="replan", source=last.scope["source"])


class _Rounds(PlanningSession):
    card, level, label = "P03", "volume", "分卷"

    def _history(self, inputs):
        turns = self.db.read(lambda c: ledger.history(c, self.book, inputs.parent))
        check(not turns or turns[-1].scope["basis"] == inputs.basis, "stale_volume")
        return turns

    def _prepare(self, row):
        check(not row["result_ref"], "volume_finished")
        inputs = self._inputs()
        turns = self._history(inputs)
        scope = json.loads(row["scope"])
        check(inputs.parent == row["parent"] and scope["basis"] == inputs.basis, "stale_volume")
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
        role = "P02" if scope["mode"] == "volume" else "P03"
        scope.update(basis=inputs.basis, version=version, provider=self.receivers[role].provider)
        if isinstance(inputs, Inputs) and inputs.pins:
            scope.update(designs=inputs.pins)
        packet = self.gateway.prepare(self._job(task, scope, inputs, turns)).frozen.fingerprint

        def enroll(c, current):
            if isinstance(inputs, Inputs):
                check(fence(c, self.book, root, inputs.designs) == inputs.pins, "expired_design")
            graph.add(
                c,
                self.book,
                "planning",
                (
                    graph.Task(
                        task,
                        "plan",
                        current.snapshot_id,
                        f"分卷轮{step}",
                        scope["mode"],
                        parent=root,
                    ),
                ),
            )
            c.execute(
                "INSERT INTO volume_steps VALUES(?,?,?,?,?,?)",
                (self.book, root, step, task, canonical(scope), packet),
            )
            return Change(
                current, (RecordRef(self.book, "卷方案轮", step, root),), successors=(task,)
            )

        req = Request(
            self.book, "planning", root, f"卷派{root}_{step}", inputs.snapshot, dict(packet=packet)
        )
        self.gateway.committer.apply(
            "volume_schedule", req, guard=self.service.guard(self._claim(root), req), write=enroll
        )
        return (step,)


class VolumePlan(_Rounds):
    def __init__(self, gateway, store, receivers, *, designs=(), **options):
        super().__init__(gateway, store, receivers, **options)
        self.designs = tuple(sorted(designs, key=lambda pair: pair[1].task))

    def _inputs(self):
        receipts = self.comparison.receipts if self.designs and self.comparison else ()
        return self.db.read(
            lambda c: read(c, self.book, self.store, designs=self.designs, receipts=receipts)
        )

    def _adoption(self):
        return self.db.read(
            lambda c: c.execute(
                """SELECT a.request_id,a.parent,t.snapshot_id,a.comparison
             FROM volume_adoptions a JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.parent
             WHERE a.book_id=? AND a.volume=1 ORDER BY a.version LIMIT 1""",
                (self.book,),
            ).fetchone()
        )

    def status(self):
        if self._adoption():
            return "adopted"
        turns = self._history(self._inputs())
        return turns[-1].decision["next"] if turns else "main"

    def _job(self, task, scope, inputs, turns):
        return self._round(
            task,
            scope,
            inputs,
            turns,
            blocks(inputs, scope, turns),
            Review if scope["mode"] == "volume" else Proposal,
        )

    def schedule(self):
        if self._adoption():
            return ()
        inputs = self._inputs()
        root = inputs.parent
        turns = self._history(inputs)
        pending = self.db.read(
            lambda c: c.execute(
                """SELECT step FROM volume_steps LEFT JOIN volume_outputs
              USING(book_id,parent,step,task_id) WHERE book_id=? AND parent=? AND result_ref IS NULL""",
                (self.book, root),
            ).fetchone()
        )
        if pending:
            return (pending[0],)
        scope = _next(turns)
        if not scope:
            return ()
        # Freeze the directory with the new window. Pending packets keep their original layout.
        if not archived() and "doubt" not in scope:
            scope["volume_index"] = True
        return self._enqueue(inputs, turns, scope)

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_volume_step")
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.parent,s.task_id,s.scope,s.packet,o.result_ref
             FROM volume_steps s LEFT JOIN volume_outputs o USING(book_id,parent,step,task_id)
             JOIN book_plan_adoptions a ON a.book_id=s.book_id AND a.next_task=s.parent
             WHERE s.book_id=? AND s.step=?""",
                (self.book, step),
            ).fetchone()
        )
        check(row, "unknown_volume_step")
        return row

    def execute(self, step):
        return self._execute(step, _assess, ledger.save)

    def trial(self):
        inputs = self._inputs()
        return self.db.read(lambda c: ledger.recover(c, inputs, approval=False))

    def candidate(self):
        inputs = self._inputs()
        return self.db.read(lambda c: ledger.recover(c, inputs, approval=True))

    def adopt(self, request_id="volume1"):
        old = self._adoption()
        if old:
            check(request_id == old["request_id"], "already_adopted")
            req = Request(
                self.book,
                "planning",
                old["parent"],
                request_id,
                self.gateway.committer.snapshot(old["snapshot_id"]),
                json.loads(old["comparison"])["approval"],
            )
            saved = self.gateway.committer.lookup("adopt_volume", req)
            check(saved, "missing_approval")
            return saved
        inputs = self._inputs()
        selected = self.db.read(lambda c: ledger.recover(c, inputs, approval=True))
        return self._approve(inputs, selected, request_id, material(selected, inputs), ledger.adopt)


class NextVolume(VolumePlan):
    """A sealed F02 receipt, not a new submission or a projected ending, owns this parent."""

    def __init__(self, gateway, store, receivers, *, receipt, **options):
        super().__init__(gateway, store, receivers, **options)
        check(type(receipt) is str and receipt.isdigit(), "wrong_handoff")
        self.receipt = receipt

    def _inputs(self):
        receipts = self.comparison.receipts if self.designs and self.comparison else ()
        return self.db.read(
            lambda c: read(
                c,
                self.book,
                self.store,
                designs=self.designs,
                receipts=receipts,
                handoff=self.receipt,
            )
        )

    def _adoption(self):
        return self.db.read(
            lambda c: c.execute(
                """SELECT a.request_id,a.parent,t.snapshot_id,a.comparison
            FROM receipts r JOIN successors z USING(book_id,receipt_id)
            JOIN volume_adoptions a ON a.book_id=z.book_id AND a.parent=z.task_id
            JOIN tasks t ON t.book_id=a.book_id AND t.task_id=a.parent
            WHERE r.book_id=? AND r.operation='handoff' AND CAST(r.receipt_id AS TEXT)=?""",
                (self.book, self.receipt),
            ).fetchone()
        )

    def _lookup(self, step):
        check(type(step) is int and step > 0, "unknown_volume_step")
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.parent,s.task_id,s.scope,s.packet,o.result_ref FROM receipts r
           JOIN successors z USING(book_id,receipt_id)
           JOIN volume_steps s ON s.book_id=z.book_id AND s.parent=z.task_id
           LEFT JOIN volume_outputs o ON o.book_id=s.book_id AND o.parent=s.parent AND o.step=s.step
           WHERE r.book_id=? AND r.operation='handoff' AND CAST(r.receipt_id AS TEXT)=? AND s.step=?""",
                (self.book, self.receipt, step),
            ).fetchone()
        )
        check(row, "unknown_volume_step")
        return row

    def adopt(self, request_id=None):
        return super().adopt(request_id or f"续卷{self.receipt}")


class RollingPlan(_Rounds):
    """The lock owner requests only missing slots; N12 controls approval and next dispatch."""

    def __init__(
        self, gateway, store, receivers, *, receipt, invalidated=(), profiles=None, budget=None
    ):
        super().__init__(gateway, store, receivers, profiles=profiles, budget=budget)
        self.receipt = receipt
        self.invalidated = tuple(invalidated)

    def _inputs(self):
        return self.db.read(
            lambda c: rolling.load_slide(
                c, graph.head(c, self.book), self.receipt, self.store, self.invalidated
            )
        )

    def _job(self, task, scope, inputs, turns):
        return self._round(task, scope, inputs, turns, rolling.blocks(inputs), Proposal)

    def _lookup(self, step):
        check(type(step) is int and step == 1, "unknown_volume_step")
        inputs = self._inputs()
        row = self.db.read(
            lambda c: c.execute(
                """SELECT s.parent,s.task_id,s.scope,s.packet,o.result_ref
             FROM volume_steps s LEFT JOIN volume_outputs o USING(book_id,parent,step,task_id)
             WHERE s.book_id=? AND s.parent=? AND s.step=1""",
                (self.book, inputs.parent),
            ).fetchone()
        )
        check(row and json.loads(row["scope"])["basis"] == inputs.basis, "stale_volume")
        return row

    def schedule(self):
        inputs = self._inputs()
        if not inputs.missing or self._history(inputs):
            return ()
        started = self.db.read(
            lambda c: c.execute(
                "SELECT 1 FROM volume_steps WHERE book_id=? AND parent=?",
                (self.book, inputs.parent),
            ).fetchone()
        )
        if started:
            self._lookup(1)
            return (1,)
        return self._enqueue(inputs, (), dict(mode="rolling"))

    def execute(self, step):
        def assess(c, slide, turns, scope, answer):
            return rolling.assess(c, slide, scope, answer, self.store)

        def save(c, current, req, n, ref, answer, decision, g):
            # Dispatch retains the partial reply. Only the merged window is reviewed.
            if g:
                answer = Proposal.model_validate(decision.pop("proposal"))
                decision = dict(decision, digest=decision["merged"], reply=decision["digest"])
            return ledger.save(c, current, req, n, ref, answer, decision, g)

        return self._execute(step, assess, save)

    def candidate(self):
        inputs = self._inputs()
        turns = self._history(inputs)
        check(len(turns) == 1, "missing_fill")
        turn = turns[0]
        merged = turn.value if turn.version else inputs.merge(turn.value)
        check(digest(merged.model_dump()) == turn.decision["merged"], "stale_volume")
        return Filled(
            merged,
            inputs.receipt,
            inputs.basis,
            turn.ref,
            inputs.parent,
            tuple(turn.decision["coupled"]),
        )
