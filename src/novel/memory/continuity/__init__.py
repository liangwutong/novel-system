"""E13. Private planning evidence and independently restricted P08 excerpts from one lock chain."""

from collections import defaultdict
from dataclasses import dataclass, field

from novel.core.material import Citation, Span
from novel.core.material.model import check, number
from novel.memory import opening, transfer
from novel.memory.replay.ledger import Frame, frames
from novel.memory.replay.projection import Event, Knowledge, Projection, project
from novel.memory.search.model import Visible


@dataclass(frozen=True, slots=True)
class News:
    recipient: int
    interval: Visible


@dataclass(frozen=True, repr=False)
class Proof:
    event: int
    moment: int | None
    kind: str
    citation: Citation


@dataclass(frozen=True, repr=False)
class Duty:
    chapter: int
    requirement: int
    status: str
    evidence: tuple[Event, ...]


def _duties(c, snapshot, projection):
    excluded = {e.event for e in projection.unresolved}
    active = {e.event: e for e in projection.events if e.event not in excluded}
    grouped = {}
    for n, r, status, event in c.execute(
        """SELECT d.chapter,d.requirement,d.status,e.event_id FROM chapter_duties d
           LEFT JOIN chapter_duty_events e USING(book_id,chapter,requirement)
           WHERE d.book_id=? AND d.chapter<=? ORDER BY d.chapter,d.requirement,e.event_id""",
        (snapshot.book_id, snapshot.last_chapter),
    ):
        grouped.setdefault((n, r, status), []).append(event)
    result = []
    for (n, r, status), ids in grouped.items():
        if status == "fulfilled":
            check(None not in ids, "missing_duty_event")
            if not all(i in active and active[i].chapter == n for i in ids):
                continue
            support = tuple(active[i] for i in ids)
        else:
            check(ids == [None], "unexpected_duty_event")
            support = ()
        result.append(Duty(n, r, status, support))
    return tuple(result)


def _roles(event, role):
    return {p.entity for p in event.parties if p.role == role}


def _position(q):
    start, end = q.spans[0], q.spans[-1]
    return start.paragraph, start.start, end.paragraph, end.end


def _inside(q, slices):
    return all(
        any(
            a.source == q.source
            and any(
                s.paragraph == p.paragraph and p.start <= s.start and s.end <= p.end
                for p in a.spans
            )
            for a in slices
        )
        for s in q.spans
    )


def _addresses(events, visible=None):
    """Do not infer a vocative from a name, or from today's spelling elsewhere."""
    result = {}
    for e in events:
        item = e.row.item
        if item.种类 != "称谓":
            continue
        detail = item.附项
        names = [q for q in e.row.mentions if q.quote == detail.新称]
        actor, target = _roles(e, "主体"), _roles(e, "所指")
        if len(names) != 1 or len(actor) != 1 or len(target) != 1:
            continue
        if visible is not None and not _inside(names[0], visible.get(e.event, ())):
            continue
        for heard in _roles(e, "听者"):
            key = next(iter(actor)), heard, next(iter(target)), detail.场合
            if None not in key and detail.场合 not in ("待证", "未说明"):
                result[key] = Proof(e.event, e.moment, item.种类, names[0])
    return result


@dataclass(frozen=True, repr=False)
class Public:
    tail: tuple[Citation, ...]
    known: tuple[Knowledge, ...]
    events: tuple[Proof, ...]
    pending: tuple[Proof, ...]
    news: tuple[Citation, ...]
    _addresses: dict

    def address(self, speaker, listener, target, occasion):
        for n in speaker, listener, target:
            number(n, 1)
        return self._addresses.get((speaker, listener, target, occasion))


@dataclass(frozen=True, repr=False)
class Continuity:
    frames: tuple[Frame, ...]
    projection: Projection
    day: int | None
    cutoff: tuple[int, int, int]
    tail: tuple[Citation, ...]
    duties: tuple[Duty, ...]
    pending: tuple[Event, ...]
    _initial: tuple
    _people: frozenset[int]
    identities: dict[str, int] = field(default_factory=dict)

    def entity(self, key):
        if key.startswith("实体") and key[2:].isdecimal():
            return int(key[2:])
        return self.identities.get(key)

    @property
    def last(self):
        return self.frames[-1]

    @property
    def receipt(self):
        return self.last.receipt

    @property
    def view(self):
        return self.projection.view

    def address(self, speaker, listener, target, occasion):
        for n in speaker, listener, target:
            number(n, 1)
        return _addresses(self.projection.events).get((speaker, listener, target, occasion))

    @property
    def agreements(self):
        return tuple(e for e in self.projection.events if e.row.item.种类 == "约定")

    def holding(self, asset, holder, *, right="持有"):
        """Require a unique still-active title and locate the exact source of its beginning."""
        number(asset, 1)
        number(holder, 1)
        key = f"实体{asset}"
        matches = [
            i
            for i in self.view.periods
            if i.asset == key
            and i.right == right
            and i.party == f"实体{holder}"
            and i.valid(self.day)
        ]
        check(
            len(matches) == 1 and not any(k[:2] == (key, right) for k in self.view.in_transit),
            "unconfirmed_holding",
        )
        point = matches[0].start
        transfer.check_disputes(self.projection, key, right=right)
        if point == (0, 0, 0):
            initial = [
                r
                for r in self._initial
                if r.subject == holder
                and r.target == asset
                and r.action == right
                and r.negative == "否"
            ]
            check(initial, "unconfirmed_holding")
            return initial[-1]
        event = next((e for e in self.projection.events if (e.chapter, *e.row.key) == point), None)
        check(
            event
            and _roles(event, "对象") == {asset}
            and (
                (
                    event.row.item.种类 == "行动"
                    and event.row.item.附项.动作 == "取得"
                    and right == "持有"
                    and _roles(event, "主体") == {holder}
                )
                or (
                    event.row.item.种类 == "物件"
                    and _roles(event, "接收方") == {holder}
                    and len(_roles(event, "交出方")) == 1
                    and None not in _roles(event, "交出方")
                )
            ),
            "unconfirmed_holding",
        )
        return event

    def _excerpt(self, interval):
        check(type(interval) is Visible, "wrong_interval")
        chapter, paragraph = interval.position
        number(chapter, 1)
        number(paragraph, 1)
        check(chapter <= len(self.frames), "outside_history")
        f = self.frames[chapter - 1]
        check(paragraph <= len(f.version.paragraphs), "outside_history")
        p = f.version.paragraphs[paragraph - 1]
        end = p.end - p.start if interval.stop is None else interval.stop
        s = Span(paragraph, interval.start, end)
        check(s.start < s.end <= p.end - p.start, "outside_history")
        if self.day is None or interval.day is None or interval.learned is None:
            return None
        number(interval.day)
        number(interval.learned)
        day = f.day_at(paragraph)
        if day is not None and interval.day != day:
            return None
        if not interval.day <= interval.learned <= self.day:
            return None
        return f.version.cite((s,))

    def visible(self, viewpoint, *, allowed=(), news=()):
        number(viewpoint, 1)
        check(viewpoint in self._people, "unknown_viewpoint")
        history = tuple(q for i in allowed if (q := self._excerpt(i)))
        updates = []
        for message in news:
            check(
                type(message) is News
                and type(message.recipient) is int
                and message.recipient == viewpoint,
                "wrong_news_recipient",
            )
            if q := self._excerpt(message.interval):
                updates.append(q)
        permitted = (*history, *updates)
        known = tuple(k for k in self.projection.known(viewpoint) if k.event is not None)
        observed = defaultdict(list)
        for k in known:
            observed[k.event].append(k)
        visible = {}
        facts = []
        for e in self.projection.events:
            doc = self.frames[e.chapter - 1].version
            safe = {q for q in e.row.citations if _inside(q, permitted)}
            for k in observed[e.event]:
                if k.text.startswith(("\n", "\r")) or k.text.endswith(("\n", "\r")):
                    continue
                hits = {
                    hit
                    for q in e.row.citations
                    for s in q.spans
                    for hit in doc.locate(s.paragraph, k.text, within=q).candidates
                }
                if len(hits) == 1:
                    safe.update(hits)
            if safe:
                visible[e.event] = safe
                facts.extend(
                    Proof(e.event, e.moment, e.row.item.种类, q)
                    for q in sorted(safe, key=_position)
                )
        pending = tuple(
            Proof(e.event, e.scene_day, "未完", q)
            for e in self.pending
            if viewpoint in _roles(e, "在场者")
            for q in e.row.citations
            if _inside(q, permitted)
        )
        excerpts = set(history)
        excerpts.update(p.citation for p in facts if not _inside(p.citation, permitted))
        tail = tuple(
            sorted(
                (q for q in excerpts if q.source.local_id == self.last.chapter),
                key=_position,
            )
        )
        return Public(
            tail,
            known,
            tuple(facts),
            pending,
            tuple(updates),
            _addresses(self.projection.events, visible),
        )


def read(c, store, snapshot, *, receipt=None, day=None):
    pages = frames(c, store, snapshot)
    check(pages and (receipt is None or pages[-1].receipt == receipt), "wrong_parent_receipt")
    last = pages[-1]
    check(
        last.snapshot.commission == snapshot.commission,
        "wrong_history_revision",
    )
    p = project(c, snapshot, pages, day=day)
    tail = tuple(q for q in p.reader if q.source.local_id == last.chapter)
    check(tail, "missing_tail")
    end = last.version.paragraphs[-1]
    pending = tuple(
        e
        for e in p.pending
        if e.chapter == last.chapter
        and (day is None or e.scene_day is not None and e.scene_day <= day)
    )
    people = frozenset(
        r[0]
        for r in c.execute(
            """SELECT entity_id FROM chapter_entities WHERE book_id=? AND kind='人物'
           AND (chapter IS NULL OR chapter<=?)""",
            (snapshot.book_id, last.chapter),
        )
    )
    # A prior proposal must still have a unique, effective anchor after any
    # correction. An unbound mention, including a namesake, is not that anchor.
    active = defaultdict(set)
    for event in p.events:
        for party in event.parties:
            if party.entity and party.role != "提及":
                active[party.name].add(party.entity)
    identities = {
        key: n
        for key, n in c.execute(
            """SELECT proposal,min(entity_id) FROM chapter_entities
           WHERE book_id=? AND chapter<=? AND proposal IS NOT NULL GROUP BY proposal HAVING count(*)=1""",
            (snapshot.book_id, last.chapter),
        )
        if active[key.partition(":")[2]] == {n}
    }
    return Continuity(
        pages,
        p,
        day,
        (last.chapter, end.number, end.end - end.start),
        tail,
        _duties(c, snapshot, p),
        pending,
        opening.happened(c, snapshot, day=day),
        people,
        identities,
    )
