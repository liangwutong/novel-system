"""Read only accepted replies. A candidate acquires plan authority in adopt(), never earlier."""

import json
from dataclasses import asdict, astuple, dataclass, replace

from novel.core.material import RecordRef, Versions
from novel.core.material.model import check
from novel.planning import actions, bounds
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .materials import digest, specification
from .protocol import Proposal, Review, check_review, project, trial


@dataclass(frozen=True)
class Turn:
    scope: dict
    value: Proposal | Review
    decision: dict
    ref: str
    version: int | None


@dataclass(frozen=True)
class Candidate:
    proposal: Proposal
    review: Review
    graph: actions.Graph
    trial: bounds.Trial
    digest: str
    source: int
    last: int


@dataclass(frozen=True)
class Adopted:
    proposal: Proposal
    graph: actions.Graph
    layout: bounds.Layout
    digest: str
    receipt: str
    task: int


def history(c, book):
    turns = []
    for row in c.execute(
        """SELECT s.step,s.scope,o.response,o.decision,o.result_ref,o.version,
            t.state,t.result_ref AS selected,r.status FROM book_plan_steps s
            JOIN book_plan_outputs o USING(book_id,step,task_id)
            JOIN tasks t USING(book_id,task_id)
            LEFT JOIN dispatch_replies r USING(book_id,task_id,attempt,result_ref)
            WHERE s.book_id=? ORDER BY s.step""",
        (book,),
    ):
        check(
            row["step"] == len(turns) + 1
            and row["state"] == "done"
            and row["selected"] == row["result_ref"]
            and row["status"] == "accepted",
            "invalid_plan_reply",
        )
        scope = json.loads(row["scope"])
        model = Review if scope["mode"] == "book" else Proposal
        turns.append(
            Turn(
                scope,
                model.model_validate_json(row["response"]),
                json.loads(row["decision"]),
                row["result_ref"],
                row["version"],
            )
        )
    return turns


def save(c, current, request, step, ref, value, result, g):
    b = request.book_id
    attempt = c.execute(
        """SELECT attempt FROM dispatch_replies
      WHERE book_id=? AND task_id=? AND result_ref=? AND status='accepted'""",
        (b, request.task_id, ref),
    ).fetchone()[0]
    if g:
        actions.save(c, g)
    c.execute(
        """INSERT INTO book_plan_outputs
          (book_id,step,task_id,attempt,request_id,result_ref,response,decision,version)
          VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            b,
            step,
            request.task_id,
            attempt,
            request.request_id,
            ref,
            canonical(value.model_dump()),
            canonical(result),
            g.version if g else None,
        ),
    )
    return Change(current, (RecordRef(b, "全书轮", step, 1),))


def summary(trial):
    return dict(
        状态=trial.status,
        摘要=trial.problem.fingerprint,
        待查=trial.problem.missing,
        联合=trial.problem.coupled,
        章位={str(i): asdict(v) for i, v in trial.schedule.windows.items()}
        if trial.schedule
        else {},
        负环=[e.basis.source for e in trial.schedule.cycle] if trial.schedule else [],
        篇幅=asdict(trial.lengths.book) if trial.lengths and trial.lengths.book else None,
    )


def candidate(c, inputs, *, through=None):
    s = inputs.snapshot
    turns = history(c, s.book_id)
    if through is not None:
        check(type(through) is int and 0 < through <= len(turns), "invalid_plan_step")
        turns = turns[:through]
    check(turns and turns[-1].decision["next"] == "comparison", "approval_required")
    last = turns[-1]
    source = last.scope["source"]
    proposal = turns[source - 1]
    check(
        last.scope["basis"] == inputs.basis == proposal.scope["basis"]
        and last.scope["proposal"] == proposal.ref
        and digest(proposal.value.model_dump()) == proposal.decision["digest"]
        and digest(last.value.model_dump()) == last.decision["digest"]
        and check_review(proposal.value, last.value, inputs.records) == "comparison",
        "stale_plan",
    )
    g = actions.load(c, s, proposal.version)
    check(tuple(g.actions.values()) == proposal.value.actions(), "candidate_drift")
    tests = trial(proposal.value, g, inputs)
    check(
        tests.status == "可行" and tests.problem.fingerprint == proposal.decision["trial"]["摘要"],
        "stale_trial",
    )
    return Candidate(
        proposal.value, last.value, g, tests, proposal.decision["digest"], source, len(turns)
    )


def adopt(c, current, inputs, selected, request, comparison):
    b = current.book_id
    g = selected.graph
    # The solver and the library were consulted outside this transaction.
    problem = trial(selected.proposal, g, inputs, prepare=True)
    check(
        problem.fingerprint == selected.trial.problem.fingerprint and current == inputs.snapshot,
        "stale_trial",
    )
    for n, value in ((selected.source, selected.proposal), (selected.last, selected.review)):
        row = c.execute(
            """SELECT o.response FROM book_plan_outputs o JOIN tasks t USING(book_id,task_id,result_ref)
                       WHERE o.book_id=? AND o.step=? AND t.state='done'""",
            (b, n),
        ).fetchone()
        check(row and row[0] == canonical(value.model_dump()), "stale_plan")
    after = replace(current, snapshot_id=f"book{g.version}", plan=current.plan + 1)
    actions.bind(c, g, "全书", after)
    root = inputs.parent
    graph.report(c, b, root, selected.digest)
    graph.approve(c, b, root)
    graph.seal(c, b, (root,))
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    graph.add(c, b, "planning", (graph.Task(task, "plan", after.snapshot_id, "首卷", "P03"),))
    c.execute(
        """INSERT INTO book_plan_adoptions
          (book_id,version,proposal,review,snapshot_id,digest,trial,comparison,request_id,next_task)
          VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            g.version,
            selected.source,
            selected.last,
            after.snapshot_id,
            selected.digest,
            canonical(dict(target=problem.layout.target, **summary(selected.trial))),
            canonical(comparison),
            request.request_id,
            task,
        ),
    )
    return Change(after, (RecordRef(b, "全书计划", g.version, after.plan),), successors=(task,))


def results(c, snapshot):
    row = c.execute(
        """SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?""",
        (snapshot.book_id, snapshot.snapshot_id),
    ).fetchone()
    check(row and tuple(row) == astuple(snapshot), "invalid_plan_snapshot")
    row = c.execute(
        """SELECT a.*,r.receipt_id,o.response,z.snapshot_id AS origin,m.manifest,m.input_sha256
        FROM book_plan_adoptions a JOIN receipts r USING(book_id,operation,request_id)
        JOIN submissions m ON m.book_id=a.book_id
        JOIN book_snapshots s ON s.book_id=a.book_id AND s.snapshot_id=a.snapshot_id
        JOIN action_bindings p ON p.book_id=a.book_id AND p.version=a.version AND p.snapshot_id=a.snapshot_id
        JOIN book_plan_outputs o ON o.book_id=a.book_id AND o.step=a.proposal AND o.version=a.version
        JOIN action_candidates z ON z.book_id=a.book_id AND z.version=a.version
        WHERE a.book_id=? AND s.plan<=? AND s.commission=? AND p.scope='全书' AND r.actual=a.snapshot_id
        ORDER BY s.plan DESC LIMIT 1""",
        (snapshot.book_id, snapshot.plan, snapshot.commission),
    ).fetchone()
    check(row, "no_adopted_plan")
    source = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?",
        (snapshot.book_id, row["origin"]),
    ).fetchone()
    p = Proposal.model_validate_json(row["response"])
    g = actions.load(c, Versions(*source), row["version"])
    check(
        digest(p.model_dump()) == row["digest"] and p.actions() == tuple(g.actions.values()),
        "candidate_drift",
    )
    problem = project(p, g, specification(row), prepare=True)
    saved = json.loads(row["trial"])
    check(
        problem.fingerprint == saved["摘要"] and problem.layout.target == saved["target"],
        "stale_trial",
    )
    layout = problem.layout
    from novel.planning.switch.ledger import overlay

    p, g = overlay(c, snapshot, p, g)
    return Adopted(p, g, layout, digest(p.model_dump()), str(row["receipt_id"]), row["next_task"])
