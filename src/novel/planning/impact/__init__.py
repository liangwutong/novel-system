"""N09. Only locked events at the current revision can discharge a prior result."""

from dataclasses import dataclass

from novel.core.material import Versions
from novel.core.material.model import MaterialError, check
from novel.memory import continuity, opening
from novel.memory.replay.projection import Event
from novel.planning import chapter, volume
from novel.workflow import graph

from . import records, search
from .index import Index, decide
from .match import Match, compare, possession

__all__ = ["Report", "Index", "decide", "read"]


@dataclass(frozen=True, repr=False)
class Report:
    snapshot: Versions
    lock: str
    index: Index
    links: dict
    terms: dict
    actions: dict
    touched: frozenset
    gaps: dict
    warnings: tuple
    overdue: tuple

    @property
    def stopped(self):
        return any(item.status == "未写明" for item in self.gaps.values())

    @property
    def failed(self):
        return tuple(k for k, v in self.actions.items() if v.status == "失效")

    @property
    def referrals(self):
        return tuple(dict.fromkeys(item.doubt for item in self.gaps.values() if item.doubt))

    def require(self, g, i):
        check(not self.stopped, "locked_deadline_missed")
        check(
            self.index.graphs.get(g.version) and self.index.graphs[g.version].digest == g.digest,
            "changed_impact_graph",
        )
        verdict = self.actions.get((g.version, i))
        check(verdict and verdict.status == "满足", "missing_direct_result")
        return verdict.route


def _initial(chain, r, condition):
    if r.state != "已核" or r.replaced_by or r.negative != "否":
        return Match("待证", (), ("初始记录未核实",))
    if r.action == "持有" and r.target and r.subject:
        problem = possession(chain, r.target, r.subject, 1, ())
        if problem:
            return problem
        owner = chain.holding(r.target, r.subject)
        if condition in ("无", "仍持有") and (
            owner == r or isinstance(owner, Event) and condition == "仍持有"
        ):
            return Match("满足", (owner.event,) if isinstance(owner, Event) else (), ())
    elif condition == "无" and r.action == "所有" and r.target and r.subject:
        try:
            owner = chain.holding(r.target, r.subject, right="所有")
        except MaterialError as exc:
            if str(exc) != "unconfirmed_holding":
                raise
        else:
            if owner == r:
                return Match("满足", (), ("已核原所有权仍有效",))
    elif condition == "无" and r.kind == "事件" and r in chain._initial:
        return Match("满足", (), ("仅证历史经过",))
    return Match("待证", (), ("缺使用时实证",))


def _changes(chain, snapshot, idx, source):
    # A removed or redirected link can no longer be found by searching today's participants.
    n = snapshot.last_chapter
    changed = {i for i, _, _ in chain.last.rows}
    named = set()
    if snapshot.memory > chain.last.memory:
        for e in chain.projection.events:
            if e.memory > chain.last.memory:
                changed.add(e.event)
        changed.update(e.event for pair in chain.projection.disputes.values() for e in pair)
    for e in chain.projection.events:
        if e.event in changed:
            named.update(f"实体{p.entity}" for p in e.parties if p.entity)
    for frame in chain.frames:
        for i, kind, row in frame.rows:
            if i in changed and kind == "change":
                named.update((row.item.主体, row.item.对象))
    keys = {k for t, items in idx.deadlines.items() if t <= n + 1 for k in items}
    for name in named:
        keys.update(idx.by_party.get(name, ()))
    for ref, ids in source.links.items():
        if changed.intersection(ids):
            keys.update(p[:2] for p in idx.users.get(ref, ()))
    return keys


def _alerted(c, chain, source):
    if not source.invalid:
        return set()
    old = chapter.results(c, chain.last.request.expected).graph
    return {old.routes[i][j - 1][k - 1] for v, i, j, k in source.invalid if v == old.version}


def _seam(cue, g, i, dep, events, outcome, source, chain):
    from novel.planning.actions.evidence import supports
    from novel.planning.actions.terms import boundary, visual

    if not (
        cue
        and dep.condition == "无"
        and cue.proved
        and (person := chain.entity(cue.viewpoint)) in chain._people
        and g.actions[i].执行者 == [cue.viewpoint]
        and not visual(boundary(source))
    ):
        return ()
    # The result link, never the position of the narrative seam, identifies the occurrence.
    return tuple(
        e.event
        for e in events
        if any(
            dep.source == o.witness
            and e.event == o.event
            and g.actions[i].行动.简称 in o.consumers
            and any(
                p.role == "感知者" and p.text == o.quote.quote and p.entity == person
                for p in e.parties
            )
            for o in cue.proved
        )
        and e.chapter == cue.pin.source.local_id
        and supports(e.row, outcome, boundary(source))
        and {p.entity for p in e.parties if p.role == "主体"} == {person}
        and (targets := {chain.entity(key) for key in outcome.对象 or source.对象})
        and None not in targets
        and {p.entity for p in e.parties if p.role == "对象"} == targets
    )


def read(c, store, snapshot, receipt, *, chain=None, cue=None, plan=None):
    b, n = snapshot.book_id, snapshot.last_chapter
    check(graph.head(c, b) == snapshot, "stale_impact")
    chain = chain or continuity.read(c, store, snapshot, receipt=receipt)
    check(
        chain.receipt == receipt and chain.last.chapter == n and not chain.last.terminal,
        "wrong_lock",
    )
    v = plan or volume.results(c, snapshot)
    book = v.book
    index = Index((book.graph, v.graph))
    evidence = records.read(c, store, chain)
    alerts = _alerted(c, chain, evidence)
    touched = _changes(chain, snapshot, index, evidence)
    uncertain = {e.event for e in chain.projection.unresolved}
    events = {e.event: e for e in chain.projection.events}
    identities = chain.identities
    records_by_id = {r.id: r for r in book.graph.memory.records}
    positions = {a.行动.简称: u.章号 for u in v.proposal.近期行动 for a in u.有序行动}
    actual = dict(chain.last.request.payload["proof"]["actual"])
    scheduled = {
        (v.graph.version, i): positions[a.行动.简称]
        for i, a in v.graph.actions.items()
        if a.行动.简称 in positions
    }
    for duty in v.duties:
        if duty.kind == "承接":
            scheduled[book.graph.version, duty.action] = duty.high
    waiting = {
        (v.graph.version, i) for i in v.graph.actions if scheduled.get((v.graph.version, i), 0) > n
    }
    waiting.update((book.graph.version, i) for i in book.graph.actions if i not in actual)
    terms = {}
    gaps = {}
    for point, dep in index.dependencies.items():
        key = point[:2]
        if key not in waiting:
            continue
        graph_version, i = key
        g = index.graphs[graph_version]
        ref = dep.source
        if dep in alerts:
            touched.add(key)
            terms[point] = Match("待证", (), ("定稿核验提出疑点",))
            continue
        if isinstance(ref, int):
            terms[point] = _initial(chain, records_by_id[ref], dep.condition)
            continue
        parent = index.graphs[ref.version]
        a = parent.actions[ref.action]
        out = parent.outcomes[ref]
        origin = ref.version, ref.action
        due = scheduled.get(origin, index.due.get(origin))
        ids = evidence.links.get(ref, ())
        if not ids and origin in waiting and (not due or due > n):
            terms[point] = Match("等待", (), ("尚未到核对位置",))
            continue
        if not ids and due:
            if ref not in gaps:
                people = [entity for t in out.对象 or a.对象 if (entity := chain.entity(t))]
                first = max(1, parent.snapshot.last_chapter + 1)
                gaps[ref] = search.scan(
                    c,
                    snapshot,
                    chain,
                    receipt,
                    first=first,
                    last=due,
                    people=people,
                    terms=(out.完成标准,),
                    allowed=search.ranges(chain, first, due),
                )
            ids = gaps[ref].events
        found = tuple(events[e] for e in ids if e in events)
        if len(found) != len(ids) or any(
            e.memory > chain.frames[e.chapter - 1].memory for e in found
        ):
            terms[point] = Match("待证", (), ("引证已隔离或修订",))
        elif uncertain.intersection(ids):
            terms[point] = Match("待证", (), ("事件有未解的身份或状态",))
        elif evidence.links.get(ref) and (proof := _seam(cue, g, i, dep, found, out, a, chain)):
            terms[point] = Match("满足", proof, ("前章当事人亲见",))
        else:
            terms[point] = compare(chain, a, out, dep.condition, found, identities=identities)
    actions = {key: decide(index.graphs[key[0]], key[1], terms) for key in sorted(waiting)}
    touched.update(key for key in actions if actions[key].status == "失效")
    overdue = []
    closed = {(d.requirement, d.chapter) for d in chain.duties if d.status == "fulfilled"}
    for item in book.proposal.要求落实表:
        if (
            item.行动 == "无"
            or item.止章 > n
            or any(k == item.要求号 and item.起章 <= t <= item.止章 for k, t in closed)
        ):
            continue
        overdue.append(item.要求号)
        quotes = opening.evidence(c, store, snapshot, item.要求号)
        quote = next(q for q in quotes if q.quote == item.原句)
        gaps[item.要求号] = search.scan(
            c,
            snapshot,
            chain,
            receipt,
            first=item.起章,
            last=item.止章,
            requirement=quote,
            allowed=search.ranges(chain, item.起章, item.止章),
        )
    return Report(
        snapshot,
        receipt,
        index,
        evidence.links,
        terms,
        actions,
        frozenset(touched & waiting),
        gaps,
        (*evidence.invalid, *evidence.pending),
        tuple(overdue),
    )
