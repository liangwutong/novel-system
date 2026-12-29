"""Transactional selection, reservation and withdrawal. Never invoke a model here."""

from dataclasses import dataclass, replace

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.gateway.dispatch import DispatchError
from novel.gateway.tools.ledger import budget
from novel.planning.book.materials import digest
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change, Effect
from novel.workflow import graph


@dataclass(frozen=True)
class Reuse:
    question_id: int
    action: str
    task: int
    result_ref: str


@dataclass(frozen=True)
class Grant:
    proof: str
    verified: tuple[Reuse, ...] = ()


def reserve(c, choice):
    req = choice.request
    b = req.book_id
    if choice.destination == "W02":
        pool, left = budget(c, b, req.task_id, "查本书")
    elif choice.destination == "L04":
        pool, left = f"example/{choice.unit}", 1
    else:
        return None
    # A call already debited by T06 no longer counts as a separate reservation.
    occupied = c.execute(
        """SELECT count(*) FROM writing_operations o WHERE book_id=? AND pool=?
        AND (state!='stale' OR started IS NOT NULL) AND NOT EXISTS
          (SELECT 1 FROM tool_rounds t WHERE t.book_id=o.book_id AND t.parent=o.task_id
             AND t.pool=o.pool AND t.charged=1)""",
        (b, pool),
    ).fetchone()[0]
    check(occupied < left, "writing_budget")
    return pool


def _successor(c, choice, grant, chapter):
    req = choice.request
    b = req.book_id
    if choice.destination in ("W02", "L04"):
        matches = [
            x
            for x in grant.verified
            if x.question_id == choice.question_id and x.action == choice.value.决定
        ]
        check(len(matches) <= 1, "ambiguous_reuse")
        if matches:
            prior = matches[0]
            task = graph.current(c, b, prior.task)
            check(
                task["state"] == "done"
                and task["outcome"] == "value"
                and task["result_ref"] == prior.result_ref
                and prior.result_ref
                and task["snapshot_id"] == req.expected.snapshot_id
                and (task["run_id"], task["chapter"]) == (req.run_id, chapter)
                and task["acceptance"] == choice.destination
                and graph.valid(c, task),
                "invalid_reuse",
            )
            return prior.task, True
    pool = reserve(c, choice)
    task = c.execute("SELECT max(task_id)+1 FROM tasks WHERE book_id=?", (b,)).fetchone()[0]
    business = digest(
        [choice.unit, choice.revision, choice.destination, choice.question_id, choice.value.决定]
    )
    role = "W03" if choice.destination == "W02" else choice.destination
    node = graph.Task(task, "check", req.expected.snapshot_id, business, role, chapter=chapter)
    graph.add(c, b, req.run_id, (node,), (graph.Edge(task, req.task_id),))
    graph.block(c, b, task, "pending_dispatch", "operation_ready")
    c.execute(
        """INSERT INTO writing_operations(book_id,task_id,business,pool,state)
        VALUES(?,?,?,?,'reserved')""",
        (b, task, business, pool),
    )
    return task, False


def release(c, gateway, req, writer, chapter, packet):
    try:
        gateway.approval.require_packet(replace(req, task_id=writer), chapter, packet, connection=c)
    except DispatchError:
        return "recheck"
    graph.resume(c, req.book_id, writer, "decision_applied")
    return "closed"


def save(c, current, choice, ref, grant, gateway, chapter):
    req = choice.request
    b = req.book_id
    review = c.execute(
        """SELECT review_id FROM send_reviews WHERE book_id=? AND target_task=?
        AND packet=? AND decision='可发送' AND NOT revoked ORDER BY review_id DESC LIMIT 1""",
        (b, req.task_id, choice.packet),
    ).fetchone()
    check(review, "missing_decision_review")
    task = None
    reused = False
    if choice.value.决定 == "可以执笔":
        packet = c.execute(
            "SELECT writer_packet FROM question_batches WHERE book_id=? AND request_id=?",
            (b, req.request_id),
        ).fetchone()[0]
        status = release(c, gateway, req, choice.writer, chapter, packet)
    else:
        task, reused = _successor(c, choice, grant, chapter)
        status = "recheck" if reused else "accepted"
    decision = c.execute(
        """INSERT INTO writing_decisions
        (book_id,unit,revision,request_id,packet,reply_ref,review_id,proof,question_id,
         action,params,destination,task_id,reused,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            b,
            choice.unit,
            choice.revision,
            req.request_id,
            choice.packet,
            ref,
            review[0],
            grant.proof,
            choice.question_id,
            choice.value.决定,
            canonical(choice.value.model_dump()),
            choice.destination,
            task,
            reused,
            status,
        ),
    ).lastrowid
    c.execute(
        """UPDATE question_entries SET disposition=CASE WHEN question_id=? THEN ?
        ELSE '未采用' END WHERE book_id=? AND request_id=? AND ordinal IS NOT NULL""",
        (choice.question_id, "已解决" if reused else "已选择", b, req.request_id),
    )
    new = task is not None and not reused
    return Change(
        current,
        (RecordRef(b, "执笔决定", decision, choice.revision),),
        successors=(task,) if new else (),
        effects=(Effect("writing_operation", str(task)),) if new else (),
    )


def withdraw(c, req, row):
    b = req.book_id
    ids = (b, req.request_id)
    c.execute("UPDATE question_batches SET active=0 WHERE book_id=? AND request_id=?", ids)
    c.execute("UPDATE writing_decisions SET status='stale' WHERE book_id=? AND request_id=?", ids)
    c.execute(
        """UPDATE question_entries SET disposition='已失效' WHERE book_id=? AND request_id=?
      AND ordinal IS NOT NULL AND disposition!='未采用'""",
        ids,
    )
    tasks = [req.task_id, req.payload["writer"]]
    if row and row["task_id"] and not row["reused"]:
        task = row["task_id"]
        # The unsealed dependency tree belongs to the outstanding entry, never to a reused item.
        tasks.extend(
            i
            for (i,) in c.execute(
                """WITH RECURSIVE branch(id) AS (
            SELECT ? UNION SELECT child.task_id FROM tasks child JOIN branch ON child.parent=branch.id
            WHERE child.book_id=? AND NOT child.sealed) SELECT id FROM branch""",
                (task, b),
            )
        )
        c.execute(
            "UPDATE writing_operations SET state='stale' WHERE book_id=? AND task_id=?", (b, task)
        )
        ack(c, b, task, "void")
    c.executemany(
        """UPDATE send_reviews SET revoked=1 WHERE book_id=? AND target_task=?
        AND NOT revoked""",
        [(b, t) for t in tasks],
    )
    c.executemany(
        """UPDATE tasks SET state='stale',reason='writing_revoked' WHERE book_id=?
        AND task_id=? AND state NOT IN ('stale','done') AND NOT sealed""",
        [(b, t) for t in tasks],
    )


def ack(c, b, task, value):
    return c.execute(
        """UPDATE outbox SET ack=? WHERE book_id=? AND kind='writing_operation'
        AND ref=? AND ack IS NULL""",
        (value, b, str(task)),
    ).rowcount
