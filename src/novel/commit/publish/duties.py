"""Publish the proof already checked by the in-transaction preflight."""

from novel.commit.preflight.events import carried
from novel.commit.preflight.identity import canonical
from novel.core.material.model import check
from novel.planning.actions import ResultRef
from novel.planning.actions.terms import bound_result, same_outcome

from . import entities


def _review_items(state):
    """Keep the location in the sealed verdict, not a second copy of the original sentences."""
    for item in state.review.verdict.逐项裁定:
        if item.阅读疑点 != "无" or item.失效前提:
            yield "V02", item.项号, state.review.receipt
    if state.terminal:
        for i, _ in enumerate(state.terminal.decision.可留疑问, 1):
            yield "F04", i, state.terminal.receipt


def _delivery(c, scope, event, approved):
    """A provisional E02 credit requires all three identities after final mention linking."""
    found = c.execute(
        """SELECT p.role,CASE WHEN e.chapter=p.chapter THEN e.proposal ELSE '实体'||e.entity_id END
           FROM event_participants p
           JOIN chapter_mentions m USING(book_id,chapter,mention_id,spelling)
           JOIN chapter_entities e ON e.book_id=p.book_id AND e.entity_id=m.entity_id
           WHERE p.book_id=? AND p.chapter=? AND p.event_id=?
             AND p.role IN ('交出方','接收方','对象')""",
        (*scope, event),
    ).fetchall()
    # A name issued in an earlier chapter must resolve to its single permanent ID.
    # Same-chapter proposals are still checked against their provisional key above.
    roles = ("交出方", "接收方", "对象")
    check(all(len(approved.get(role, ())) == 1 for role in roles), "unresolved_delivery")
    expected = {role: next(iter(approved[role])) for role in roles}
    prior = {}
    if scope[1] > 1 and any(key.startswith("拟议") for key in expected.values()):
        for key, entity in c.execute(
            """SELECT proposal,entity_id FROM chapter_entities
               WHERE book_id=? AND chapter<? AND proposal IN (?,?,?)""",
            (*scope, *expected.values()),
        ):
            prior.setdefault(key, set()).add(entity)
    check(
        len(found) == 3 and dict(found) == {r: canonical(k, prior) for r, k in expected.items()},
        "unresolved_delivery",
    )


def references(plan, upper, local, parents):
    """Expand only the result links attested by E08. P07 and P03 numbers need not match."""
    b = plan.graph.snapshot.book_id
    volume = plan.position.volume
    v = volume.graph
    parent_by_label = {a.行动.简称: n for n, a in v.actions.items()}
    assigned = {a.行动.简称 for a in plan.position.actions}
    links = {}
    for i, action in plan.graph.actions.items():
        label = action.行动.简称
        n = parent_by_label.get(label)
        for j, outcome in enumerate(action.预期结果, 1):
            if i in parents:
                source = parents[i]
                support = upper[source, j]
                links[ResultRef(b, volume.book.graph.version, source, j)] = support
            else:
                support = local.get((i, j))
                if not support:
                    continue
            links[ResultRef(b, plan.graph.version, i, j)] = support
            if i in parents or (
                label in assigned
                and n
                and f"上案:{v.version}:{n}:{j}" in action.依据
                and same_outcome(
                    bound_result(v.actions[n], v.actions[n].预期结果[j - 1]),
                    bound_result(action, outcome),
                )
            ):
                links[ResultRef(b, v.version, n, j)] = support
    return links


def write(c, after, state, rows):
    """Use corrected ordinals for verdicts and stable (batch, item) keys for final IDs."""
    scope = after.book_id, after.last_chapter
    position = state.plan.position
    book = position.volume.book
    opening = book.graph.snapshot.memory
    placements = dict(state.problem.placements)
    results = {x.要求号: x.结果项 for x in book.proposal.要求落实表}
    changes = state.review.aggregate.changes
    final = {row.key: event for event, kind, row in rows if kind == "change"}

    def event_for(index):
        event = final.get(changes[index - 1].key)
        check(event, "missing_duty_event")
        return event

    parents = {i: d.action for i, d in carried(state.plan)}
    refs = references(state.plan, state.evidence, state.local_evidence, parents)
    c.executemany(
        """INSERT INTO chapter_result_events
           (book_id,chapter,version,action_id,result_no,event_id) VALUES(?,?,?,?,?,?)""",
        (
            (*scope, key.version, key.action, key.item, event_for(k))
            for key, support in refs.items()
            for k in support
        ),
    )
    duties, links, deliveries = [], [], {}
    for n in position.requirements:
        action, result = placements[n], results[n]
        support = state.evidence.get((action, result))
        check(support, "missing_duty_event")
        duties.append((*scope, opening, n, book.graph.version, "fulfilled", action, result))
        links.extend((*scope, n, event_for(index)) for index in support)

    # A book action can carry no user requirement. Check its final role bindings too.
    for support in (*state.evidence.values(), *state.local_evidence.values()):
        for index in support:
            row = changes[index - 1]
            if row.item.种类 == "物件" and row.item.后态 == "已接收":
                deliveries[event_for(index)] = row.key
    if deliveries:
        approved = entities.bindings(state)
        for event, key in deliveries.items():
            _delivery(c, scope, event, approved[key])

    for status, numbers in (("preparation", position.preparations), ("ban_checked", position.bans)):
        duties.extend((*scope, opening, n, book.graph.version, status, None, None) for n in numbers)
    c.executemany(
        """INSERT INTO chapter_duties
           (book_id,chapter,opening,requirement,plan_version,status,action_id,result_no)
           VALUES(?,?,?,?,?,?,?,?)""",
        duties,
    )
    c.executemany(
        """INSERT INTO chapter_duty_events(book_id,chapter,requirement,event_id)
           VALUES(?,?,?,?)""",
        links,
    )
    c.executemany(
        """INSERT INTO chapter_review_items(book_id,chapter,source,item_no,receipt_id)
           VALUES(?,?,?,?,?)""",
        ((*scope, *item) for item in _review_items(state)),
    )
