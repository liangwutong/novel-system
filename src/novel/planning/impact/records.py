"""N09. Replay the locked plan's evidence, before applying any newer memory interpretation."""

from collections import defaultdict
from typing import NamedTuple

from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.gateway.dispatch import journal
from novel.planning import chapter
from novel.planning.actions import ResultRef
from novel.prompts import RoundKey
from novel.verify.review.protocol import Comparison


class Pending(NamedTuple):
    chapter: int
    version: int
    issue: int
    premise: int
    text: str


class Records(NamedTuple):
    links: dict[ResultRef, tuple[int, ...]]
    invalid: tuple[tuple[int, int, int, int], ...]
    pending: tuple[Pending, ...]


def _links(c, frame, plan):
    from novel.commit.preflight.events import carried
    from novel.commit.publish.duties import references

    b = frame.snapshot.book_id
    data = frame.request.payload
    check(data["plan"] == plan.receipt and plan.chapter == frame.chapter, "wrong_impact_plan")
    by_result = defaultdict(list)
    for version, i, j, event in c.execute(
        """SELECT version,action_id,result_no,event_id FROM chapter_result_events
           WHERE book_id=? AND chapter=? ORDER BY version,action_id,result_no,event_id""",
        (b, frame.chapter),
    ):
        by_result[ResultRef(b, version, i, j)].append(event)
    # Locks predating this archive still have their original E13 duty receipts.
    if "result_proof" not in data:
        check(not by_result, "changed_result_links")
        return {}
    changed = tuple(n for n, kind, _ in frame.rows if kind == "change")
    positions = {event: k for k, event in enumerate(changed, 1)}
    book = plan.position.volume.book.graph
    parents = {i: d.action for i, d in carried(plan)}
    upper, local = {}, {}
    for ref, events in by_result.items():
        check(all(e in positions for e in events), "changed_result_links")
        indexes = tuple(positions[e] for e in events)
        if ref.version == book.version:
            upper[ref.action, ref.item] = indexes
        elif ref.version == plan.graph.version and ref.action not in parents:
            local[ref.action, ref.item] = indexes
    check(
        fingerprint([sorted(upper.items()), sorted(local.items())]) == data["result_proof"],
        "changed_result_links",
    )
    expected = {
        ref: tuple(changed[k - 1] for k in support)
        for ref, support in references(plan, upper, local, parents).items()
    }
    check(expected == {key: tuple(ids) for key, ids in by_result.items()}, "changed_result_links")
    for i, j, n in data.get("pointed", ()):
        check(
            1 <= n <= len(changed)
            and expected.get(ResultRef(b, plan.graph.version, i, j)) == (changed[n - 1],),
            "changed_result_links",
        )
    return expected


def _verdict(c, frame):
    # The selected compare turn is bound by the review digest in the lock request.
    # Reopening a live review after a lock would consult different execution authority.
    b = frame.snapshot.book_id
    data = frame.request.payload
    receipt, digest = data["review"]
    row = c.execute(
        """SELECT r.*,t.result_ref FROM candidate_review_turns r JOIN tasks t
        USING(book_id,task_id) JOIN receipts d ON d.book_id=t.book_id AND d.task_id=t.task_id
            AND d.operation='dispatch' AND d.actual=t.snapshot_id
        WHERE r.book_id=? AND r.writer=? AND t.snapshot_id=?
        ORDER BY r.step DESC LIMIT 1""",
        (b, data["writer"], frame.request.expected.snapshot_id),
    ).fetchone()
    check(row and row["mode"] == "compare", "changed_impact_review")
    raw = journal.selected(c, b, row["task_id"], row["result_ref"], RoundKey("V02", "compare"))
    answer = Comparison.model_validate_json(raw)
    check(
        fingerprint([row["basis"], row["packet"], row["result_ref"], answer.model_dump()])
        == digest,
        "changed_impact_review",
    )
    flags = dict(
        c.execute(
            """SELECT item_no,receipt_id FROM chapter_review_items
        WHERE book_id=? AND chapter=? AND source='V02'""",
            (b, frame.chapter),
        )
    )
    check(
        flags == {v.项号: receipt for v in answer.逐项裁定 if v.失效前提 or v.阅读疑点 != "无"},
        "changed_impact_review",
    )
    return answer


def _premises(plan):
    # V02 numbers the groups sent by P07 before the seam consumes any old dependency.
    for i, a in enumerate(plan.proposal.必要结果及依据, 1):
        active = plan.graph.actions[i].前提
        for j, group in enumerate(a.前提, 1):
            term = group[0]
            resolved = f"记录{plan.records[term.引用]}" if term.引用 in plan.records else term.引用
            if (
                len(group) == 1
                and j <= len(active)
                and len(active[j - 1]) == 1
                and active[j - 1][0].引用 == resolved
                and active[j - 1][0].条件 == term.条件
            ):
                yield (plan.graph.version, i, j, 1), None
            else:
                yield (
                    None,
                    a.行动.简称 + "：" + "、".join(t.引用 + "（" + t.条件 + "）" for t in group),
                )
    for later in plan.proposal.后续保留事项:
        yield None, later.待写项 + "。" + later.影响


def read(c, store, chain) -> Records:
    """chain is the already verified E13 continuity for this book and snapshot."""
    links = {}
    for frame in chain.frames:
        plan = chapter.results(c, frame.request.expected)
        for ref, ids in _links(c, frame, plan).items():
            check(ref not in links, "duplicate_result")
            links[ref] = ids
    choices = dict(enumerate(_premises(plan), 1))
    invalid, pending = {}, []
    for item in _verdict(c, chain.last).逐项裁定:
        for n in item.失效前提:
            check(n in choices, "changed_impact_review")
            point, text = choices[n]
            if point:
                invalid[point] = None
            else:
                pending.append(Pending(plan.chapter, plan.graph.version, item.项号, n, text))
    return Records(links, tuple(invalid), tuple(pending))
