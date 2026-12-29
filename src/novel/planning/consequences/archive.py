"""Read results from their exact published links, never from their planned deadline."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from novel.core.material import Citation
from novel.core.material.model import check, number
from novel.memory import opening
from novel.memory.continuity import _inside
from novel.memory.replay.ledger import frames
from novel.memory.replay.projection import Event, Knowledge, Projection, project
from novel.planning import book, bounds
from novel.planning.actions import ResultRef


@dataclass(frozen=True, repr=False)
class Responsibility:
    result: ResultRef
    record: Citation
    low: int
    high: int
    status: str
    events: tuple[Event, ...]


@dataclass(frozen=True)
class End:
    status: str
    missing: tuple[int, ...]
    pending: tuple[int, ...]
    # Reverse order for inspection only; route alternatives remain separate in graph.routes.
    actions: tuple[tuple[int, int], ...]


@dataclass(frozen=True, repr=False)
class History:
    start: Event | None
    choices: tuple[Event, ...]
    effects: tuple[Event, ...]
    knowledge: tuple[Knowledge, ...]


@dataclass(frozen=True, repr=False)
class Trace:
    event: Event
    beneficiaries: tuple[int, ...]
    people: dict[int, History]
    downstream: tuple[int, ...]


def _ids(e, *roles):
    return {p.entity for p in e.parties if p.role in roles and p.entity}


@dataclass(frozen=True, repr=False)
class Report:
    plan: book.Adopted
    projection: Projection
    responsibilities: dict[int, Responsibility]
    left: int
    words: bounds.Interval
    target: int | None
    actual: dict[int, int]

    def proof(self, ref):
        return tuple(
            {
                e.event: e
                for d in self.responsibilities.values()
                if d.result == ref
                for e in d.events
            }.values()
        )

    def ending(self, materials):
        pending = []
        missing = []
        graph = self.plan.graph
        required = {}
        for n, d in self.responsibilities.items():
            if (
                d.status == "待取证"
                or d.record not in materials
                or any(not _inside(e.row.source, materials) for e in d.events)
            ):
                missing.append(n)
            elif d.status == "待写":
                pending.append(n)
                required[d.result.action] = n
        order = []
        for a in reversed(graph.order):
            if a in required:
                order.append((a, required[a]))
                for group in graph.routes[a]:
                    for dep in group:
                        if (
                            isinstance(dep.source, ResultRef)
                            and dep.source.version == graph.version
                        ):
                            required.setdefault(dep.source.action, required[a])
        return End(
            "read" if missing else "write" if pending else "design",
            tuple(missing),
            tuple(pending),
            tuple(order),
        )

    def trace(self, event, people=(), *, notes=()):
        number(event, 1)
        for n in people:
            number(n, 1)
        out = self.projection
        events = out.events
        order = {e.event: i for i, e in enumerate(events)}
        check(event in order, "unknown_result")
        index = order[event]
        root = events[index]
        data = root.row.item
        beneficiaries = (
            _ids(root, "接收方")
            if data.种类 == "物件" and data.后态 == "已接收" and root not in out.unresolved
            else set()
        )
        actors = _ids(root, "主体", "交出方") | beneficiaries | set(people)
        statement = getattr(data.附项, "命题", getattr(data.附项, "结果", None))
        # Identical words alone do not identify a message. H01 notes are paragraph links,
        # so ambiguous positions must be resolved by W02 before they can join this path.
        spread = {event}
        if statement not in (None, "待证", "未说明") and notes:
            counts = Counter(e.position[:2] for e in events)
            causes = defaultdict(set)
            for n in notes:
                if not n.counter:
                    causes[n.position].update(n.causes)
            reached = {root.position[:2]} if counts[root.position[:2]] == 1 else set()
            for e in events[index + 1 :]:
                place = e.position[:2]
                if (
                    counts[place] == 1
                    and causes[place] & reached
                    and e.row.item.种类 in ("知情", "言语")
                    and e.row.item.附项.命题 == statement
                ):
                    reached.add(place)
                    spread.add(e.event)
        known = {}
        for person, observations in out.observations.items():
            facts = tuple(
                k
                for k in observations
                if k.event == event
                or (k.event in spread and k.role == "知情者" and statement == k.text)
            )
            if facts:
                actors.add(person)
                known[person] = facts
        paths = {}
        for actor in sorted(actors):

            def involved(e, actor=actor):
                return actor in _ids(e, "主体", "交出方", "接收方", "知情者", "对象")

            prior = [e for e in events[:index] if involved(e)]
            choices = tuple(e for e in prior if e.row.item.种类 in ("行动", "约定", "言语", "物件"))
            effects = tuple(e for e in events[index + 1 :] if involved(e))
            paths[actor] = History(
                prior[0] if prior else None, choices, effects, known.get(actor, ())
            )
        g = self.plan.graph
        later = {
            a
            for d in self.responsibilities.values()
            if root in d.events
            for a, _, _ in g.reverse.get(d.result, ())
        }
        for person in beneficiaries | known.keys():
            later.update(g.by_actor.get(f"实体{person}", ()))
        return Trace(
            root, tuple(sorted(beneficiaries)), paths, tuple(sorted(later - self.actual.keys()))
        )


def read(c, store, snapshot):
    adopted = book.results(c, snapshot)
    g = adopted.graph
    pages = frames(c, store, snapshot)
    projection = project(c, snapshot, pages)
    last = pages[-1].request.payload["proof"] if pages else None
    actual = dict(last["actual"]) if last else {}
    locked = tuple(last["words"][: len(pages)]) if last else ()
    check(not last or last["plan"] == g.version, "stale_result_graph")
    available = bounds.lengths(adopted.layout, locked=locked)
    check(available.book, "length_conflict")
    total = available.book
    used = sum(locked)
    room = bounds.Interval(total.low - used, None if total.high is None else total.high - used)
    target = adopted.layout.target
    seen = {e.event: e for e in projection.events}
    for e in projection.unresolved:
        seen.pop(e.event, None)
    evidence = {}
    for n, action, item, ch, event in c.execute(
        """SELECT d.requirement,d.action_id,d.result_no,d.chapter,e.event_id
        FROM chapter_duties d LEFT JOIN chapter_duty_events e USING(book_id,chapter,requirement)
        WHERE d.book_id=? AND d.chapter<=? AND d.status='fulfilled' AND d.plan_version=?
        AND d.opening=? ORDER BY d.chapter,e.event_id""",
        (snapshot.book_id, snapshot.last_chapter, g.version, g.snapshot.memory),
    ):
        key = (n, action, item, ch)
        evidence.setdefault(key, []).append(seen.get(event))
    by_name = {v.行动.简称: i for i, v in g.actions.items()}
    versions = {}
    duties = {}
    for x in adopted.proposal.要求落实表:
        n = x.要求号
        if n not in g.requirements:
            continue
        i = by_name[x.行动]
        result = ResultRef(snapshot.book_id, g.version, i, x.结果项)
        originals = opening.evidence(c, store, snapshot, n, versions=versions)
        record = next((q for q in originals if q.quote == x.原句), None)
        check(record, "changed_requirement")
        ch = actual.get(i)
        basis = tuple(evidence.get((n, i, x.结果项, ch), ()))
        if ch and x.起章 <= ch <= x.止章 and basis and all(e and e.chapter == ch for e in basis):
            status = "已兑现"
        else:
            status = "待取证" if ch or x.止章 <= len(pages) else "待写"
            basis = ()
        duties[n] = Responsibility(result, record, x.起章, x.止章, status, basis)
    check(duties.keys() == set(g.requirements), "missing_landing")
    return Report(
        adopted,
        projection,
        duties,
        len(adopted.layout.chapters) - len(pages),
        room,
        None if target is None else target - used,
        actual,
    )


@dataclass(frozen=True, repr=False)
class Promise:
    record: Citation
    status: str
    actions: tuple[int, ...]
    evidence: tuple[Citation, ...]


def promises(c, store, g, confirmed=()):
    """Use the prior D07 decision. A closed promise remains a dependency, not a new demand."""
    proofs = {("承诺", n): used for n, used in confirmed}
    check(len(proofs) == len(confirmed), "duplicate_promise")
    out = {}
    versions = {}

    def quotes(n):
        return opening.evidence(c, store, g.snapshot, n, versions=versions)

    for key, status in g.progress(confirmed=proofs).items():
        kind, n = key
        if kind == "承诺":
            related = set(g.by_record.get(n, ()))
            related.update(i for i, _, _ in g.reverse.get(n, ()))
            out[n] = Promise(
                quotes(n)[0],
                status,
                tuple(sorted(related)),
                tuple(q for used in proofs.get(key, ()) for q in quotes(used)),
            )
    return out
