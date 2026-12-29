"""N12. Reconcile the whole non-final volume before locking its last chapter."""

import json
from collections import defaultdict

from novel.core.material.model import check
from novel.planning import bounds, chapter
from novel.planning.actions import ResultRef
from novel.planning.volume.protocol import duties

from .events import carried


def _due(c, volume, actual):
    # The active P03 window may no longer contain the first chapters of this volume.
    row = c.execute(
        "SELECT trial FROM volume_adoptions WHERE book_id=? AND version=?",
        (volume.graph.snapshot.book_id, volume.graph.version),
    ).fetchone()
    check(row, "missing_volume")
    windows = {int(i): bounds.Interval(**w) for i, w in json.loads(row[0])["章位"].items()}
    todo = defaultdict(list)
    for duty in duties(volume.book, volume.index, windows):
        at = duty.low if duty.kind == "准备" else actual.get(duty.action)
        check(at is not None and duty.low <= at <= duty.high, "missing_parent_result")
        todo[at].append(duty)
    return todo


def _evidence(plan, links, required, receipts, *, current):
    """A preparation needs its own P07 result. It never credits the eventual handoff."""
    v = plan.position.volume
    b, n = plan.graph.snapshot.book_id, plan.chapter
    assignments = {m.责任号: m.行动 for m in v.proposal.近期行动[0].承接}
    names = {a.行动.简称: i for i, a in plan.graph.actions.items()}
    rows = {r.要求号: r for r in v.book.proposal.要求落实表}

    def results(g, i):
        check(i in g.actions, "missing_action_link")
        found = [
            links.get(ResultRef(b, g.version, i, j))
            for j in range(1, len(g.actions[i].预期结果) + 1)
        ]
        check(found and all(found), "unproved_volume_result")
        return found

    if current:
        for i in plan.graph.actions:
            results(plan.graph, i)
    for d in required:
        i = names.get(assignments.get(d.id))
        check(i, "missing_action_link")
        if d.kind == "准备":
            for k in d.requirements:
                check(
                    k in plan.position.preparations
                    and (current or (n, k, "preparation") in receipts),
                    "missed_preparation",
                )
            results(plan.graph, i)
            continue
        proof = results(v.book.graph, d.action)
        for k in d.requirements:
            landing = rows[k]
            check(landing.起章 <= n <= landing.止章, "missed_deadline")
            check(
                k in plan.position.requirements
                and (current or receipts.get((n, k, "fulfilled")) == proof[landing.结果项 - 1]),
                "missing_duty_event",
            )


def _bans(rows, first, last, receipts, checked):
    for x in rows:
        if x.行动 == "无":
            for at in range(max(first, x.起章), min(last, x.止章) + 1):
                found = (
                    x.要求号 in checked if at == last else (at, x.要求号, "ban_checked") in receipts
                )
                check(found, "unchecked_ban")


def verify(c, snapshot, plan, chain, actual, support, local):
    v, n = plan.position.volume, plan.chapter
    if v.index == len(v.book.layout.ends) or n != v.book.layout.ends[v.index - 1]:
        return
    from novel.commit.publish.duties import references
    from novel.memory import continuity
    from novel.planning.impact.records import _links

    first = v.book.proposal.分卷草案[v.index - 1].首章
    todo = _due(c, v, dict(actual))
    check(all(first <= at <= n for at in todo), "wrong_action_slot")
    receipts = {}
    if first < n:
        history = continuity.read(c, chain.store, snapshot, receipt=plan.start_receipt)
        receipts = {
            (d.chapter, d.requirement, d.status): tuple(e.event for e in d.evidence)
            for d in history.duties
        }
        unresolved = {e.event for e in history.projection.unresolved}
        valid = {
            e.event
            for e in history.projection.events
            if e.event not in unresolved and e.memory <= history.frames[e.chapter - 1].memory
        }
        for at in sorted(todo.keys() - {n}):
            frame = history.frames[at - 1]
            prior = chapter.results(c, frame.request.expected)
            links = {
                ref: ids for ref, ids in _links(c, frame, prior).items() if valid.issuperset(ids)
            }
            _evidence(prior, links, todo[at], receipts, current=False)

    # Keep candidate change ordinals separate from already published event IDs.
    parents = {i: d.action for i, d in carried(plan)}
    links = references(plan, support, local, parents)
    _bans(v.book.proposal.要求落实表, first, n, receipts, plan.position.bans)
    _evidence(plan, links, todo[n], receipts, current=True)
