"""Tool debits and evidence rows share the U05 transaction of the accepted decision."""

from dataclasses import dataclass

from novel.core.material import RecordRef
from novel.gateway.dispatch import Job
from novel.gateway.schema import Accepted
from novel.prompts.compile.model import canonical
from novel.storage.commit import Change
from novel.workflow import graph

from .protocol import READ, Inquiry, Proceed, Read, Return, fingerprint, require


def budget(c, book, parent, action, *, decision=None):
    """Stable chapter/node, decision and request pools. No task attempt in the key."""
    row = graph.current(c, book, parent)
    if action in ("查本书", READ):
        chapter = row["chapter"]
        pool = f"chapter/{chapter}" if chapter else f"node/{parent}"
        cap = 2
    elif action in ("请求范例", "查范例", "扩读原作"):
        require(type(decision) is int and decision > 0)
        pool = f"{action}/{decision}"
        cap = 1 if action == "请求范例" else 2
    elif action == "申请子任务":
        used = c.execute(
            "SELECT count(*) FROM tasks WHERE book_id=? AND root=? AND kind='specialty'",
            (book, row["root"]),
        ).fetchone()[0]
        return f"root/{row['root']}", 0 if row["depth"] >= 2 or row["kind"] == "idea" else max(
            0, 6 - used
        )
    else:
        raise ValueError("unknown_tool")
    used = c.execute(
        "SELECT coalesce(sum(charged),0) FROM tool_rounds WHERE book_id=? AND pool=?", (book, pool)
    ).fetchone()[0]
    return pool, max(0, cap - used)


def stop(c, req, reason):
    parent = graph.current(c, req.book_id, req.parent)
    if parent["optional"] and reason == "tool_limit":
        graph.skip(c, req.book_id, req.parent, "limit")
    else:
        graph.block(c, req.book_id, req.parent, reason, "review_evidence")


@dataclass(frozen=True, slots=True)
class Turn:
    job: Job
    inquiry: Inquiry
    pins: tuple[str, ...]
    broker: object

    def check(self, value):
        q = self.inquiry
        try:
            if type(value) is Proceed:
                return True
            if type(value) is Return:
                for e in value.依据:
                    _, p = q.item(e.材料编号)
                    require(
                        e.段号 == p.anchor
                        and p.focus.quote.find(e.引句) == p.focus.quote.rfind(e.引句) >= 0
                    )
                return True
            if type(value) is not Read or READ not in self.job.tools:
                return False
            return len({q.bounds(item) for item in value.条目}) == len(value.条目)
        except ValueError:
            return False

    def write(self, c, current, accepted, ref):
        q = self.inquiry
        req = q.request
        book, task = req.book_id, req.task_id
        ctx = q.context(self.pins)
        row = graph.current(c, book, task)
        require(
            type(accepted) is Accepted
            and accepted.kind == "decision"
            and self.check(accepted.value)
            and accepted.choice == accepted.value.决定
            and current == req.expected
            and row["state"] == "review"
            and row["parent"] == req.parent
            and row["scope"] == ctx
            and row["result_ref"] == ref
        )
        self.broker.confirm(q, self.pins)
        pool, left = budget(c, book, req.parent, READ)
        rows = []
        cost = 0
        if accepted.choice == READ:
            for pos, item in enumerate(accepted.value.条目, 1):
                i, start, stop_at = q.bounds(item)
                question = canonical(item.model_dump())
                bounds = canonical([i, start, stop_at])
                token = fingerprint([ctx, question, bounds])
                previous = c.execute(
                    """SELECT task_id,position,status,coverage,gap FROM tool_evidence
                    WHERE book_id=? AND query_hash=? AND status IN ('ok','empty')
                    ORDER BY task_id LIMIT 1""",
                    (book, token),
                ).fetchone()
                if not previous:
                    cost = 1
                data = tuple(previous) if previous else (None, None, "pending", None, None)
                rows.append((book, task, pos, token, question, bounds, self.pins[i], *data))
        if cost > left:
            stop(c, req, "tool_limit")
            rows = []
            cost = 0
        elif accepted.choice == "退回":
            stop(c, req, "tool_return")
        c.execute(
            "INSERT INTO tool_rounds VALUES(?,?,?,?,?,?,?,?,?)",
            (book, task, req.parent, pool, accepted.choice, cost, left - cost, ctx, ref),
        )
        c.executemany("INSERT INTO tool_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        return Change(current, (RecordRef(book, "工具决定", task, 1),))
