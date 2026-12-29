"""P07 registrations and adoption. Only the adoption transaction issues the closing permit."""

import json
from dataclasses import astuple, dataclass, replace

from novel.core.material import RecordRef, Versions
from novel.core.material.model import check
from novel.planning import actions, bounds, ending, volume
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.planning.book.protocol import Review
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from . import materials, questions
from .protocol import Proposal, assess_review, obligations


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
    questions: tuple


@dataclass(frozen=True)
class Adopted:
    graph: actions.Graph
    proposal: Proposal
    review: Review
    digest: str
    questions: tuple
    task: int
    chapter: int
    start_receipt: str
    receipt: str
    permit: str | None
    position: volume.Position
    branch: str
    records: dict
    trial_end: int = 0
    entrance: tuple = ()

    @property
    def version(self):
        return self.graph.version

    @property
    def pending(self):
        return tuple(q.id for q in self.questions if q.state == "可选" and q.scene > self.trial_end)

    @property
    def start(self):
        return tuple(s.原句 for s in self.proposal.起点原句)


def history(c, b, root):
    turns = []
    for row in c.execute(
        """SELECT s.step,s.scope,o.response,o.decision,o.result_ref,o.version,
        t.state,t.result_ref AS selected,r.status FROM chapter_plan_steps s
        JOIN chapter_plan_outputs o USING(book_id,parent,step,task_id)
        JOIN tasks t ON t.book_id=s.book_id AND t.task_id=s.task_id AND t.parent=s.parent
        LEFT JOIN dispatch_replies r ON r.book_id=s.book_id AND r.task_id=s.task_id
        AND r.attempt=o.attempt AND r.result_ref=o.result_ref
        WHERE s.book_id=? AND s.parent=? ORDER BY s.step""",
        (b, root),
    ):
        check(
            row["step"] == len(turns) + 1
            and row["state"] == "done"
            and row["selected"] == row["result_ref"]
            and row["status"] == "accepted",
            "invalid_chapter_reply",
        )
        scope = json.loads(row["scope"])
        model = Review if scope["mode"] == "chapter" else Proposal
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
        """SELECT attempt FROM dispatch_replies WHERE book_id=? AND task_id=?
         AND result_ref=? AND status='accepted'""",
        (b, request.task_id, ref),
    ).fetchone()[0]
    if g:
        actions.save(c, g)
        questions.register(c, request, value, g.version, result["origins"])
    elif result["next"] != "read":
        questions.decide(c, b, result["version"], result["answers"])
    c.execute(
        """INSERT INTO chapter_plan_outputs
          (book_id,parent,step,task_id,attempt,request_id,result_ref,response,decision,version)
          VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            request.parent,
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
    return Change(current, (RecordRef(b, "章方案轮", step, request.parent),))


def recover(c, inputs, *, approval):
    b = inputs.snapshot.book_id
    turns = history(c, b, inputs.parent)
    check(turns and turns[0].version and turns[0].scope["basis"] == inputs.basis, "missing_chapter")
    source = turns[-1].scope.get("source", len(turns))
    src = turns[source - 1]
    check(src.version and src.scope["basis"] == inputs.basis, "missing_chapter")
    check(src.decision["digest"] == digest(src.value.model_dump()), "chapter_drift")
    trial = materials.trial(inputs)
    check(src.decision["trial"]["摘要"] == trial.problem.fingerprint, "trial_drift")
    if not approval:
        return trial
    last = turns[-1]
    check(
        last.decision["next"] == "comparison"
        and last.scope["basis"] == inputs.basis
        and last.scope["proposal"] == src.ref
        and trial.status == "可行"
        and last.decision["digest"] == digest(last.value.model_dump()),
        "approval_required",
    )
    action, answers = assess_review(inputs, src.value, last.value)
    check(action == "comparison", "approval_required")
    registered = questions.read(c, b, src.version)
    questions.verify(registered, src.value, answers)
    g = actions.load(c, inputs.snapshot, src.version)
    check(
        g.digest == src.decision["graph"]
        and g.data.parents == [inputs.position.volume.graph.version],
        "wrong_graph",
    )
    return Candidate(
        src.value, last.value, g, trial, src.decision["digest"], source, len(turns), registered
    )


def _read(c, b, version):
    row = c.execute(
        """SELECT a.*,p.response AS proposal_data,o.response AS review_data,p.decision AS info,
                         z.snapshot_id AS basis,r.receipt_id
         FROM chapter_plan_adoptions a
         JOIN chapter_plan_outputs p ON p.book_id=a.book_id AND p.parent=a.parent AND p.step=a.proposal AND p.version=a.version
         JOIN chapter_plan_outputs o ON o.book_id=a.book_id AND o.parent=a.parent AND o.step=a.review
         JOIN action_candidates z ON z.book_id=a.book_id AND z.version=a.version
         JOIN action_bindings l ON l.book_id=a.book_id AND l.snapshot_id=a.snapshot_id AND l.version=a.version
         LEFT JOIN receipts r ON r.book_id=a.book_id AND r.operation=a.operation AND r.request_id=a.request_id AND r.actual=a.snapshot_id
         WHERE a.book_id=? AND a.version=?""",
        (b, version),
    ).fetchone()
    check(row, "missing_chapter")
    p = Proposal.model_validate_json(row["proposal_data"])
    review = Review.model_validate_json(row["review_data"])
    proof = json.loads(row["comparison"])["approval"]
    check(
        digest(p.model_dump()) == row["digest"] == proof["proposal"]
        and review.结论 == "可采用"
        and digest(review.model_dump()) == proof["review"]
        and json.loads(row["trial"])["摘要"] == proof["trial"],
        "chapter_drift",
    )
    registered = questions.read(c, b, version)
    questions.verify(registered, p, {x.编号: x for x in review.核对项 if x.类别 == "待决项"})
    return row, p, review, registered, proof


def require_single(c, book, root):
    check(
        not c.execute(
            "SELECT 1 FROM trial_rounds WHERE book_id=? AND parent=? AND status<>'original'",
            (book, root),
        ).fetchone(),
        "trial_pending",
    )


def adopt(c, current, inputs, selected, req, comparison, *, trial_branch=None):
    b = current.book_id
    position = volume.next_chapter(c, current, inputs.position.chapter)
    root = position.task
    g = selected.graph
    if trial_branch is None:
        require_single(c, b, root)
    else:
        check(
            c.execute(
                """SELECT 1 FROM trial_selections s JOIN trial_branches v USING(book_id,parent,branch)
            WHERE book_id=? AND parent=? AND branch=? AND version=? AND writer IS NOT NULL""",
                (b, root, trial_branch, g.version),
            ).fetchone(),
            "trial_not_selected",
        )
    merge = c.execute(
        """SELECT m.version,m.packet,t.state,t.outcome FROM chapter_merges m
           JOIN tasks t USING(book_id,task_id) WHERE m.book_id=? AND m.parent=?""",
        (b, root),
    ).fetchone()
    if merge:
        check(
            merge["state"] == "done"
            and (
                merge["outcome"] != "value"
                or merge["version"] != g.version
                or comparison["approval"].get("decision", {}).get("packet") == merge["packet"]
            ),
            "merge_decision_required",
        )
    check(
        current == inputs.snapshot
        and root == inputs.parent
        and position.rebuild == inputs.position.rebuild
        and position.boundary == inputs.position.boundary
        and position.volume.receipt == inputs.position.volume.receipt
        and materials.trial(inputs, prepare=True).fingerprint == selected.trial.problem.fingerprint,
        "stale_chapter",
    )
    if position.boundary:
        check(not any(q.state == "可选" for q in selected.questions), "new_decision_not_permitted")
    if position.ending:
        closing = ending.approval(c, current, position)
        check(
            closing
            and closing.digest == inputs.closing.digest
            and closing.decision == inputs.closing.decision,
            "stale_closing",
        )
    after = replace(current, snapshot_id=f"chapter{g.version}", plan=current.plan + 1)
    actions.bind(c, g, f"第{position.chapter}章", after)
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    graph.add(
        c,
        b,
        "planning",
        (
            graph.Task(
                task,
                "prepare",
                after.snapshot_id,
                f"章公开{position.chapter}",
                "P08",
                chapter=position.chapter,
            ),
        ),
    )
    if trial_branch:
        graph.block(c, b, task, "trial_handoff", "selected_receipt_verified")
    elif any(q.state == "可选" for q in selected.questions):
        graph.block(c, b, task, "pending_questions", "question_handler_ready")
    c.execute(
        """INSERT INTO chapter_plan_adoptions
       (book_id,parent,volume_version,branch,version,proposal,review,snapshot_id,digest,trial,comparison,request_id,chapter,next_task)
       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            root,
            position.volume.graph.version,
            trial_branch or ("rebuild" if position.rebuild else "main"),
            g.version,
            selected.source,
            selected.last,
            after.snapshot_id,
            selected.digest,
            canonical(summary(selected.trial)),
            canonical(comparison),
            req.request_id,
            position.chapter,
            task,
        ),
    )

    def confirmed(db, before, proposed, version):
        check(
            db is c and before == current and proposed == after and version == g.version,
            "wrong_confirmation",
        )
        row, proposal, _, _, proof = _read(db, b, version)
        check(
            row["parent"] == root
            and row["snapshot_id"] == after.snapshot_id
            and row["basis"] == current.snapshot_id
            and proof == comparison["approval"],
            "unconfirmed_plan",
        )
        return ending.Chapter(
            digest=row["digest"],
            review=proof["review"],
            trial=proof["trial"],
            requirements=position.requirements,
            duties=obligations(proposal.actions()),
            words=selected.trial.lengths.chapters[position.chapter - 1],
        )

    if inputs.final:
        permit = ending.issue(c, current, after, position, g.version, confirmed)
        c.execute(
            "UPDATE chapter_plan_adoptions SET permit=? WHERE book_id=? AND version=?",
            (permit.digest, b, g.version),
        )
    else:
        _read(c, b, g.version)
    if position.boundary:
        row = c.execute(
            """SELECT d.decision_id FROM chapter_boundaries z JOIN writing_decisions d
            ON d.book_id=z.book_id AND d.decision_id=z.decision_id WHERE z.book_id=? AND z.root=?""",
            (b, root),
        ).fetchone()
        # J03 adjudicates each question. Approving a plan only closes the handoff.
        c.execute(
            "UPDATE writing_decisions SET status='closed' WHERE book_id=? AND decision_id=?",
            (b, row["decision_id"]),
        )
    graph.report(c, b, root, selected.digest)
    graph.approve(c, b, root)
    graph.seal(c, b, (root,))
    return Change(after, (RecordRef(b, "章计划", position.chapter, g.version),), successors=(task,))


def results(c, snapshot, chapter=None):
    b = snapshot.book_id
    n = snapshot.last_chapter + 1 if chapter is None else chapter
    check(type(n) is int and n >= 1, "wrong_chapter")
    raw = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (b, snapshot.snapshot_id)
    ).fetchone()
    check(raw and tuple(raw) == astuple(snapshot), "wrong_chapter_snapshot")
    approved = c.execute(
        """SELECT a.version FROM chapter_plan_adoptions a JOIN book_snapshots s USING(book_id,snapshot_id)
                   WHERE a.book_id=? AND a.chapter=? AND s.plan<=? AND s.commission=? ORDER BY s.plan DESC LIMIT 1""",
        (b, n, snapshot.plan, snapshot.commission),
    ).fetchone()
    check(approved, "missing_chapter")
    row, p, review, registered, proof = _read(c, b, approved[0])
    source = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (b, row["basis"])
    ).fetchone()
    basis = Versions(*source)
    data = json.loads(row["info"])
    g = actions.load(c, basis, row["version"])
    parent = volume.results(c, basis)
    check(
        row["receipt_id"]
        and g.digest == data["graph"]
        and g.data.parents == [row["volume_version"]]
        and parent.graph.version == row["volume_version"],
        "wrong_lineage",
    )
    # A digest verifies the stored version, not that an older adoption respected its parent.
    # Rebuilt trial branches can split actions and have a separate signed lineage.
    if not row["branch"].startswith("trial"):
        from novel.planning.volume.constraints import _honor

        labels = {a.行动.简称: i for i, a in parent.graph.actions.items()}
        slot = parent.proposal.近期行动[0]
        check(slot.章号 == n and len(slot.有序行动) == len(g.actions), "wrong_action_slot")
        for i, prior in enumerate(slot.有序行动, 1):
            index = labels.get(prior.行动.简称)
            check(index and g.actions[i].行动.简称 == prior.行动.简称, "wrong_action_link")
            _honor(parent.graph, index, g.actions[i], (), {})
    start, interval = volume.ledger.origin(c, basis, parent)
    position = volume.Position(
        parent,
        n,
        row["parent"],
        start,
        tuple(parent.proposal.近期行动[0].有序行动),
        tuple(data["requirements"]),
        tuple(data["preparations"]),
        tuple(data["bans"]),
        interval,
        parent.index == len(parent.book.layout.ends),
    )
    trial_end = 0
    if row["branch"].startswith("trial"):
        from novel.core.rights.policy import fingerprint

        trial = c.execute(
            "SELECT manifest FROM trial_selections WHERE book_id=? AND parent=? AND branch=?",
            (b, row["parent"], row["branch"]),
        ).fetchone()
        check(trial and trial[0], "trial_not_selected")
        manifest = json.loads(trial[0])
        trial_end = manifest["last_scene"]
        check(
            proof["decision"]["selected"] == fingerprint(manifest)
            and 1 <= trial_end <= len(p.场次与候选材料编号),
            "changed_selection",
        )
    return Adopted(
        g,
        p,
        review,
        row["digest"],
        registered,
        row["next_task"],
        n,
        position.start_receipt,
        str(row["receipt_id"]),
        row["permit"],
        position,
        row["branch"],
        data["records"],
        trial_end,
        tuple(data.get("entrance", ())),
    )
