"""Persist the source, decision and binding separately. Only adoptions dispatch."""

import json
from dataclasses import asdict, dataclass, replace

from novel.core.material import RecordRef, Request, Versions
from novel.core.material.model import check
from novel.planning import actions, book, bounds
from novel.planning.book.ledger import summary
from novel.planning.book.materials import digest
from novel.planning.book.protocol import Review, check_review
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .constraints import _honor, review_plan, trial
from .materials import fence
from .protocol import Proposal, restatement, window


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
    index: int
    book: book.Adopted
    proposal: Proposal
    graph: actions.Graph
    window: tuple[int, ...]
    receipt: str
    task: int
    duties: tuple


@dataclass(frozen=True)
class Rebuild:
    prior: int
    targets: tuple[str, ...]
    evidence: str


@dataclass(frozen=True)
class Position:
    volume: Adopted
    chapter: int
    task: int
    start_receipt: str
    actions: tuple
    requirements: tuple
    preparations: tuple
    bans: tuple
    length: bounds.Interval
    ending: bool
    rebuild: Rebuild | None = None
    boundary: dict | None = None


def history(c, b, root):
    turns = []
    for row in c.execute(
        """SELECT s.step,s.scope,o.response,o.decision,o.result_ref,o.version,
        t.state,t.result_ref AS selected,r.status FROM volume_steps s
        JOIN volume_outputs o USING(book_id,parent,step,task_id)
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
            "invalid_volume_reply",
        )
        scope = json.loads(row["scope"])
        model = Review if scope["mode"] == "volume" else Proposal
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
    c.execute(
        """INSERT INTO volume_outputs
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
    return Change(current, (RecordRef(b, "卷方案轮", step, request.parent),))


def recover(c, inputs, *, approval, through=None):
    s = inputs.snapshot
    turns = history(c, s.book_id, inputs.parent)
    if through is not None:
        check(
            approval and type(through) is int and 0 < through <= len(turns), "invalid_volume_step"
        )
        turns = turns[:through]
    if approval and turns and turns[-1].scope["mode"] == "volume":
        selected = turns[-1].scope["source"]
        check(type(selected) is int and 0 < selected < len(turns), "invalid_volume_step")
    else:
        selected = next((i for i in range(len(turns), 0, -1) if turns[i - 1].version), None)
    check(selected, "approval_required")
    src = turns[selected - 1]
    check(
        inputs.basis == src.scope["basis"]
        and digest(src.value.model_dump()) == src.decision["digest"],
        "stale_proposal",
    )
    g = actions.load(c, s, src.version)
    check(
        tuple(g.actions.values()) == src.value.actions()
        and g.data.parents == [inputs.book.graph.version],
        "wrong_lineage",
    )
    tests = trial(inputs, src.value, g)
    check(tests.problem.fingerprint == src.decision["trial"]["摘要"], "stale_trial")
    if not approval:
        return tests
    last = turns[-1]
    check(
        tests.status == "可行"
        and last.decision["next"] == "comparison"
        and last.scope["source"] == selected
        and last.scope["proposal"] == src.ref
        and last.scope["basis"] == inputs.basis
        and last.decision["digest"] == digest(last.value.model_dump())
        and check_review(review_plan(inputs, src.value), last.value, inputs.opening.records)
        == "comparison",
        "approval_required",
    )
    if src.scope.get("restate"):
        restatement(turns[src.scope["source"] - 1], src.value, last.value)
    return Candidate(src.value, last.value, g, tests, src.decision["digest"], selected, len(turns))


def adopt(c, current, inputs, selected, req, comparison):
    b = current.book_id
    root = inputs.parent
    check(fence(c, b, root, inputs.designs) == inputs.pins, "expired_design")
    g = selected.graph
    problem = trial(inputs, selected.proposal, g, prepare=True)
    check(
        problem.fingerprint == selected.trial.problem.fingerprint and current == inputs.snapshot,
        "stale_trial",
    )
    for n, value in ((selected.source, selected.proposal), (selected.last, selected.review)):
        row = c.execute(
            """SELECT o.response FROM volume_outputs o JOIN tasks t USING(book_id,task_id,parent,result_ref)
                       WHERE o.book_id=? AND o.parent=? AND o.step=? AND t.state='done'""",
            (b, root, n),
        ).fetchone()
        check(row and row[0] == canonical(value.model_dump()), "stale_volume")
    after = replace(current, snapshot_id=f"volume{g.version}", plan=current.plan + 1)
    actions.bind(c, g, problem.scope, after)
    graph.report(c, b, root, selected.digest)
    graph.approve(c, b, root)
    graph.seal(c, b, (root,))
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    n = inputs.window[0]
    record = summary(selected.trial)
    if inputs.transition:
        record.update(
            上章锁据=inputs.base.problem.last_receipt,
            首章区间=asdict(selected.trial.lengths.chapters[n - 1]),
        )
    role = "F03" if inputs.index == len(inputs.book.layout.ends) else "P07"
    graph.add(
        c,
        b,
        "planning",
        (graph.Task(task, "plan", after.snapshot_id, f"第{n}章", role, chapter=n),),
    )
    c.execute(
        """INSERT INTO volume_adoptions
      (book_id,parent,volume,book_version,version,proposal,review,snapshot_id,digest,trial,comparison,request_id,chapter,next_task)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            root,
            inputs.index,
            inputs.book.graph.version,
            g.version,
            selected.source,
            selected.last,
            after.snapshot_id,
            selected.digest,
            canonical(record),
            canonical(comparison),
            req.request_id,
            n,
            task,
        ),
    )
    return Change(after, (RecordRef(b, "分卷计划", inputs.index, g.version),), successors=(task,))


def results(c, snapshot):
    from .protocol import duties

    b = snapshot.book_id
    upper = book.results(c, snapshot)
    row = c.execute(
        """SELECT a.*,r.receipt_id,o.response,z.snapshot_id AS origin
           FROM volume_adoptions a JOIN receipts r USING(book_id,operation,request_id)
           JOIN book_snapshots s ON s.book_id=a.book_id AND s.snapshot_id=a.snapshot_id
           JOIN action_bindings p ON p.book_id=a.book_id AND p.version=a.version AND p.snapshot_id=a.snapshot_id
           JOIN volume_outputs o ON o.book_id=a.book_id AND o.parent=a.parent AND o.step=a.proposal AND o.version=a.version
           JOIN action_candidates z ON z.book_id=a.book_id AND z.version=a.version
           WHERE a.book_id=? AND a.book_version=? AND s.plan<=? AND s.commission=? AND r.actual=a.snapshot_id
           ORDER BY s.plan DESC LIMIT 1""",
        (b, upper.graph.version, snapshot.plan, snapshot.commission),
    ).fetchone()
    check(row, "missing_volume")
    source = c.execute(
        "SELECT * FROM book_snapshots WHERE book_id=? AND snapshot_id=?", (b, row["origin"])
    ).fetchone()
    p = Proposal.model_validate_json(row["response"])
    g = actions.load(c, Versions(*source), row["version"])
    check(
        digest(p.model_dump()) == row["digest"]
        and p.actions() == tuple(g.actions.values())
        and g.data.parents == [upper.graph.version],
        "candidate_drift",
    )
    from novel.planning.switch.ledger import overlay

    p, g = overlay(c, snapshot, p, g)
    v = upper.proposal.分卷草案[row["volume"] - 1]
    slots = window(v.首章, v.末章, row["chapter"] - 1)
    intervals = {int(k): bounds.Interval(**v) for k, v in json.loads(row["trial"])["章位"].items()}
    # An intact window needs no new proposal. The impact receipt moves the cursor
    # while action references still use the original, untrimmed graph.
    carry = c.execute(
        """SELECT i.chapter,i.root,i.start FROM chapter_impacts i
       JOIN receipts r USING(book_id,operation,request_id)
       JOIN successors s ON s.book_id=r.book_id AND s.receipt_id=r.receipt_id AND s.task_id=i.root
       JOIN book_snapshots z ON z.book_id=r.book_id AND z.snapshot_id=r.actual
       WHERE i.book_id=? AND i.version=? AND i.role IN ('P07','F03') AND i.chapter<=?
         AND z.commission=? AND z.plan<=? AND z.memory<=?
       ORDER BY i.chapter DESC LIMIT 1""",
        (
            b,
            g.version,
            snapshot.last_chapter + 1,
            snapshot.commission,
            snapshot.plan,
            snapshot.memory,
        ),
    ).fetchone()
    task = row["next_task"]
    if carry:
        from .protocol import Start

        slots = tuple(n for n in slots if n >= carry["chapter"])
        check(slots and slots[0] == carry["chapter"], "outside_window")
        p = p.model_copy(
            update={
                "真实起点": Start.model_validate(json.loads(carry["start"])["origin"]),
                "近期行动": [u for u in p.近期行动 if u.章号 in slots],
            }
        )
        task = carry["root"]
    active = {m.责任号 for u in p.近期行动 for m in u.承接} | {r.责任号 for r in p.远期条件}
    remaining = tuple(d for d in duties(upper, row["volume"], intervals) if d.id in active)
    assigned = {d.id: d.action for d in remaining if d.kind == "承接"}
    labels = {a.行动.简称: i for i, a in g.actions.items()}
    for slot in p.近期行动:
        for link in slot.承接:
            if link.责任号 in assigned:
                check(link.行动 in labels, "wrong_action_link")
                _honor(upper.graph, assigned[link.责任号], g.actions[labels[link.行动]], (), {})
    return Adopted(
        row["volume"],
        upper,
        p,
        g,
        slots,
        str(row["receipt_id"]),
        task,
        remaining,
    )


def dispatch(c, book):
    """The volume receipt stays immutable. Only a signed handoff can replace its root."""
    row = c.execute(
        """SELECT coalesce(r.root,z.root,v.next_task) FROM (
        SELECT book_id,chapter,version,next_task FROM volume_adoptions
        UNION ALL SELECT book_id,chapter,version,root FROM chapter_impacts WHERE role IN ('P07','F03')
        ) v
        LEFT JOIN chapter_rebuilds r USING(book_id,chapter)
        LEFT JOIN chapter_boundaries z ON z.book_id=v.book_id AND z.chapter=v.chapter AND z.original=v.next_task
        WHERE v.book_id=? AND v.chapter=? ORDER BY v.version DESC LIMIT 1""",
        (book, graph.next_chapter(c, book)),
    ).fetchone()
    return row[0] if row else None


def boundary_request(c, snapshot, original, decision):
    """Bind the accepted W03 application to the old plan and the exact unpublished writer."""
    row = c.execute(
        """SELECT a.chapter,a.next_task,a.branch,a.digest,p.response,x.response AS public,
           d.action,d.params,d.proof,d.packet,d.reply_ref,d.resolution,d.question_id,d.task_id,
           q.writer,e.detail,o.result_ref
        FROM chapter_plan_adoptions a JOIN chapter_plan_outputs p ON p.book_id=a.book_id AND p.parent=a.parent AND p.step=a.proposal
        JOIN release_steps x ON x.book_id=a.book_id AND x.parent=a.next_task
        JOIN question_batches q ON q.book_id=a.book_id AND q.snapshot_id=a.snapshot_id AND q.writer=x.writer AND q.active
        JOIN writing_decisions d ON d.book_id=q.book_id AND d.request_id=q.request_id
        JOIN send_reviews v ON v.book_id=a.book_id AND v.review_id=d.review_id AND v.target_task=q.decision_task
            AND v.packet=d.packet AND v.decision='可发送' AND NOT v.revoked
        JOIN writing_operations o ON o.book_id=d.book_id AND o.task_id=d.task_id AND o.state='done'
        LEFT JOIN question_entries e ON e.book_id=d.book_id AND e.request_id=d.request_id AND e.question_id=d.question_id
        WHERE a.book_id=? AND a.snapshot_id=? AND a.parent=? AND d.decision_id=? AND d.status='recheck'
           AND d.destination='P07' AND d.action IN ('提请规划','退回任务')""",
        (snapshot.book_id, snapshot.snapshot_id, original, decision),
    ).fetchone()
    check(
        row and row["resolution"] and json.loads(row["resolution"])["result"] == row["result_ref"],
        "unverified_boundary",
    )
    req = Request(
        snapshot.book_id,
        "planning",
        row["next_task"],
        f"章定界{decision}",
        snapshot,
        dict(decision=decision, evidence=digest(tuple(row))),
        branch=row["branch"],
    )
    return req, row


def _boundary(c, snapshot, v, task):
    record = c.execute(
        """SELECT z.decision_id,z.request_id,r.input_sha256 FROM chapter_boundaries z
        JOIN receipts r ON r.book_id=z.book_id AND r.operation=z.operation AND r.request_id=z.request_id
        JOIN successors s ON s.book_id=r.book_id AND s.receipt_id=r.receipt_id AND s.position=0 AND s.task_id=z.root
        WHERE z.book_id=? AND z.original=? AND z.root=? AND r.actual=?""",
        (snapshot.book_id, v.task, task, snapshot.snapshot_id),
    ).fetchone()
    if not record:
        return None
    req, row = boundary_request(c, snapshot, v.task, record["decision_id"])
    check(
        req.request_id == record["request_id"] and req.fingerprint == record["input_sha256"],
        "changed_boundary",
    )
    params = json.loads(row["params"])
    params.pop("目标问题号", None)
    detail = json.loads(row["detail"]) if row["detail"] else {}
    return dict(
        申请=params,
        对象=detail.get("subject", "本次任务"),
        原问题=detail.get("focus", "整单"),
        上次公开任务=json.loads(row["public"]),
        原章计划=json.loads(row["response"]),
        限制="只核本次申请对当前章的影响。保留无关安排与硬约束。仅把成立的决定落实到计划，申请不是事实。不得重开同题；有硬缺口明确退回。",
    )


def _rebuild(c, snapshot, volume, root):
    from novel.writing.draft.handoff import ACTIVE

    row = c.execute(
        f"""SELECT r.prior,r.targets,r.evidence
        FROM chapter_rebuilds r JOIN chapter_plan_adoptions a
             ON a.book_id=r.book_id AND a.parent=r.original AND a.chapter=r.chapter
        JOIN candidate_handoffs h ON h.book_id=a.book_id AND h.parent=a.next_task
             AND h.writer=r.prior AND h.snapshot_id=a.snapshot_id AND h.chapter=a.chapter
        LEFT JOIN chapter_boundaries z ON z.book_id=r.book_id AND z.chapter=r.chapter
        WHERE r.book_id=? AND r.root=? AND r.original=coalesce(z.root,?) AND a.volume_version=? AND a.snapshot_id=?
        AND h.revision=(SELECT max(revision) FROM {ACTIVE}
                        WHERE book_id=h.book_id AND parent=h.parent)
        AND (a.permit IS NULL OR EXISTS(SELECT 1 FROM terminal_permits t
                WHERE t.book_id=a.book_id AND t.digest=a.permit AND t.state='revoked'))""",
        (snapshot.book_id, root, volume.task, volume.graph.version, snapshot.snapshot_id),
    ).fetchone()
    check(row, "invalid_rebuild")
    targets = json.loads(row["targets"])
    check(
        isinstance(targets, list) and targets and all(isinstance(t, str) for t in targets),
        "invalid_rebuild_target",
    )
    return Rebuild(row["prior"], tuple(targets), row["evidence"])


def origin(c, snapshot, v):
    """Both live positions and historical D12 adoptions need the same physical lock."""
    start = v.proposal.真实起点
    n = snapshot.last_chapter + 1
    if n == 1:
        return start.收据, bounds.lengths(v.book.layout).chapters[0]
    if start.来源 != "交接":
        row = c.execute(
            "SELECT start FROM chapter_impacts WHERE book_id=? AND chapter=?", (snapshot.book_id, n)
        ).fetchone()
        check(row, "missing_impact")
        return start.收据, bounds.Interval(**json.loads(row[0])["length"])
    row = c.execute(
        """SELECT a.trial,ch.receipt_id FROM volume_adoptions a
       JOIN successors z ON z.book_id=a.book_id AND z.task_id=a.parent
       JOIN receipts r ON r.book_id=z.book_id AND r.receipt_id=z.receipt_id AND r.operation='handoff'
       JOIN chapters ch ON ch.book_id=a.book_id AND ch.chapter_no=a.chapter-1
       WHERE a.book_id=? AND a.version=? AND a.chapter=? AND CAST(r.receipt_id AS TEXT)=?""",
        (snapshot.book_id, v.graph.version, snapshot.last_chapter + 1, v.proposal.真实起点.收据),
    ).fetchone()
    check(row, "wrong_handoff")
    proof = json.loads(row[0])
    check(proof.get("上章锁据") == str(row[1]), "wrong_lock")
    return proof["上章锁据"], bounds.Interval(**proof["首章区间"])


def length(c, snapshot, v):
    return origin(c, snapshot, v)[1]


def next_chapter(c, snapshot, chapter):
    b = snapshot.book_id
    check(
        graph.head(c, b) == snapshot
        and type(chapter) is int
        and chapter == graph.next_chapter(c, b),
        "not_adjacent",
    )
    v = results(c, snapshot)
    task = dispatch(c, b)
    root = graph.current(c, b, task)
    terminal = v.index == len(v.book.layout.ends)
    check(
        root["chapter"] == chapter == v.window[0]
        and root["run_id"] == "planning"
        and root["kind"] == "plan"
        and root["parent"] is None
        and root["acceptance"] == ("F03" if terminal else "P07")
        and root["state"] in ("ready", "running", "waiting", "review")
        and root["snapshot_id"] == snapshot.snapshot_id
        and graph.valid(c, root),
        "not_dispatched",
    )
    boundary = _boundary(c, snapshot, v, task) if task != v.task else None
    unit = v.proposal.近期行动[0]
    actual = {m.责任号 for m in unit.承接}

    def required(kind):
        return tuple(
            sorted(
                {n for d in v.duties if d.id in actual and d.kind == kind for n in d.requirements}
            )
        )

    bans = tuple(
        x.要求号
        for x in v.book.proposal.要求落实表
        if x.行动 == "无" and x.起章 <= chapter <= x.止章
    )
    receipt, interval = origin(c, snapshot, v)
    return Position(
        v,
        chapter,
        task,
        receipt,
        tuple(unit.有序行动),
        required("承接"),
        required("准备"),
        bans,
        interval,
        terminal,
        _rebuild(c, snapshot, v, task) if task != v.task and not boundary else None,
        boundary,
    )
