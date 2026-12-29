"""Check each batch independently and materialize candidate C03 rows in narrative order."""

from dataclasses import dataclass, field, replace
from typing import NamedTuple

from novel.core.rights import Window
from novel.core.rights.policy import require
from novel.library.evidence import Description, Event, Name, Quote, Record, Relation, Scene
from novel.library.evidence.checks import locate, validate

from .protocol import Answer
from .windows import Batch


class Gap(NamedTuple):
    batch: int
    reason: str
    aliases: tuple[Window, ...]


@dataclass(frozen=True, slots=True)
class Group:
    responsibility: Window
    records: tuple[Record, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Report:
    groups: tuple[Group, ...]
    open: tuple[int, ...]
    chapters: tuple[tuple[int, str], ...]
    gaps: tuple[Gap, ...]
    annotations: tuple[tuple[Batch, Answer], ...] = field(repr=False)
    paused: bool = False


def _unique(line, text):
    start = line.find(text)
    require(start >= 0, "missing_quote")
    require(line.find(text, start + 1) < 0, "ambiguous_quote")
    return start


def _mark(mark, batch, lines):
    require(mark.段号 <= len(batch.slices), "alias")
    own = batch.slices[mark.段号 - 1]
    line = lines[own.first]
    evidence = mark.扩引 or mark.原句
    start = _unique(line, evidence)
    require(own.start <= start and start + len(evidence) <= own.end, "neighbor_quote")
    start += _unique(evidence, mark.原句)
    return Window(own.first, start, own.last, start + len(mark.原句))


def _extent(mark, batch, lines):
    """Restore only layout whitespace up to this owned slice's edges. Never edit a quote."""
    point = _mark(mark, batch, lines)
    own = batch.slices[mark.段号 - 1]
    text = lines[point.first]
    start = own.start if text[own.start : point.start].isspace() else point.start
    end = own.end if text[point.end : own.end].isspace() else point.end
    return Window(point.first, start, point.last, end)


def _adjacent(left, right, lines):
    if left.last == right.first:
        return left.end == right.start
    return (
        left.last < right.first
        and left.end == len(lines[left.last])
        and right.start == 0
        and not any(lines[n] for n in range(left.last + 1, right.first))
    )


def verify(answer, batch, lines, previous):
    """Reject missing or duplicate ownership before interpreting any actions."""
    last = None
    actions = set()
    resumed = set()
    actors = set()
    carry = {}
    parts = []
    for index, scene in enumerate(answer.场景):
        first = _extent(scene.首, batch, lines)
        tail = _extent(scene.尾, batch, lines)
        require(
            (first.first, first.start) <= (tail.first, tail.start)
            and (first.last, first.end) <= (tail.last, tail.end),
            "coverage",
        )
        span = Window(first.first, first.start, tail.last, tail.end)
        require(
            _adjacent(last, span, lines)
            if last
            else (span.first, span.start)
            == (batch.responsibility.first, batch.responsibility.start),
            "coverage",
        )
        require(not scene.续前场 or (not index and previous is not None), "scene_break")
        last = span
        parts.append(span)
        marks = [
            *scene.规则,
            *(p.引证 for p in scene.参与者),
            *(a.引证 for a in scene.动作),
            *(r.引证 for r in scene.关系),
        ]
        require(scene.声音, "missing_voice")
        for voice in scene.声音:
            prior = None
            require(voice.原句, "missing_voice")
            for line in voice.原句:
                window = _extent(line, batch, lines)
                require(not prior or _adjacent(prior, window, lines), "broken_voice")
                prior = window
                marks.append(line)
        for mark in marks:
            owned = _mark(mark, batch, lines)
            require(span.covers(owned), "outside_scene")
            if mark.扩引:
                start = _unique(lines[owned.first], mark.扩引)
                require(
                    span.covers(Window(owned.first, start, owned.last, start + len(mark.扩引))),
                    "outside_scene",
                )
        people = {}
        for person in scene.参与者:
            require(person.号 not in actors and person.原称 in person.引证.原句, "actor")
            actors.add(person.号)
            people[person.号] = person.原称
        starts = {p.号: _mark(p.引证, batch, lines) for p in scene.参与者}
        for relation in scene.关系:
            require(
                relation.从 in people and relation.至 in people and relation.从 != relation.至,
                "relation",
            )
            to = _mark(relation.引证, batch, lines)
            require(
                all(
                    (starts[n].first, starts[n].start) <= (to.last, to.end)
                    for n in (relation.从, relation.至)
                ),
                "relation",
            )
        carry = dict(previous) if scene.续前场 else {}
        for action in scene.动作:
            require(action.号 not in actions and bool(action.结果.strip()) != action.未完, "action")
            actions.add(action.号)
            if action.接前号:
                old = previous.get(action.接前号) if previous else None
                require(
                    scene.续前场
                    and old
                    and not action.行动者
                    and action.接前号 not in resumed
                    and (old.原称, old.对象, old.问题) == (action.原称, action.对象, action.问题),
                    "broken_action",
                )
                resumed.add(action.接前号)
                carry.pop(action.接前号)
            else:
                require(people.get(action.行动者) == action.原称, "actor")
                who = starts[action.行动者]
                to = _mark(action.引证, batch, lines)
                require((who.first, who.start) <= (to.last, to.end), "actor")
            require(action.号 not in carry, "duplicate_action")
            if action.未完:
                carry[action.号] = action
    require(
        last and (last.last, last.end) == (batch.responsibility.last, batch.responsibility.end),
        "coverage",
    )
    return tuple(parts), carry


def materialize(rows, lines, prepared, selection, counts):
    """Stable local numbers, never copied from a model. No implicit name merge."""
    records = []
    events = {}
    prev = {}
    scenes = []

    def add(data, quotes):
        kind = type(data)
        n = counts[kind] = counts.get(kind, 0) + 1
        records.append(Record(n, data, quotes))
        return n

    def quote(mark, b):
        return Quote(prepared.version, b.slices[mark.段号 - 1].first, mark.扩引 or mark.原句)

    def ordered(items, b):
        def by_phrase(item):
            w = _mark(item.引证, b, lines)
            return w.first, w.start, w.end

        return sorted(items, key=by_phrase)

    def full(start, stop):
        return tuple(
            Quote(
                prepared.version,
                n,
                lines[n][
                    start.start if n == start.first else 0 : stop.end if n == stop.last else None
                ],
            )
            for n in range(start.first, stop.last + 1)
            if lines[n]
        )

    for batch, answer, parts in rows:
        for text, span in zip(answer.场景, parts, strict=True):
            if not text.续前场:
                scenes.append([])
            scenes[-1].append((batch, text, span))
    for scene in scenes:
        start, before, first = scene[0]
        end, _, last = scene[-1]
        voices = [m.原句 for _, s, _ in scene for v in s.声音 for m in v.原句]
        names = tuple(p.原称 for _, s, _ in scene for p in s.参与者)
        rules = [q.原句 for _, s, _ in scene for q in s.规则]
        original = full(first, last)
        sid = add(
            Scene(
                narrator=before.视角,
                participants=names,
                occasion=before.场合,
                readable=Window(
                    start.readable.first, start.readable.start, end.readable.last, end.readable.end
                ),
                speech=voices[0],
                response=voices[1] if len(voices) > 1 else None,
                limits="；".join(rules) or None,
            ),
            original,
        )
        add(
            Description(
                target="scene",
                object_id=sid,
                search=before.场合,
                voice=f"人称{before.人称}，叙述距离{before.距离}",
                revision="L01-1",
            ),
            original,
        )
        for b, s, _ in scene:
            people = {}
            for p in ordered(s.参与者, b):
                people[p.号] = add(
                    Name(scene=sid, person=counts.get(Name, 0) + 1, original=p.原称),
                    (quote(p.引证, b),),
                )
            for r in ordered(s.关系, b):
                add(
                    Relation(
                        sender=people[r.从],
                        recipient=people[r.至],
                        before=r.原状 or None,
                        after=r.变化,
                        scope=s.场合,
                    ),
                    (quote(r.引证, b),),
                )
            carry = {
                k: v for k, v in prev.items() if s.续前场 and k not in {a.接前号 for a in s.动作}
            }
            for a in ordered(s.动作, b):
                cited = quote(a.引证, b)
                if a.接前号:
                    idx = prev[a.接前号]
                    old = records[idx]
                    records[idx] = replace(
                        old,
                        quotes=(*old.quotes, cited),
                        data=old.data.model_copy(update={"result": a.结果 or None}),
                    )
                else:
                    idx = len(records)
                    add(
                        Event(
                            scene=sid,
                            actor=people[a.行动者],
                            target=a.对象,
                            choice=a.选择,
                            result=a.结果 or None,
                            goal=a.所求 or None,
                            obstacle=a.限制 or None,
                            nature=a.性质,
                        ),
                        (cited,),
                    )
                events[idx] = a.未完
                if a.未完:
                    carry[a.号] = idx
            prev = carry
    begin, finish = rows[0][0].responsibility, rows[-1][0].responsibility
    area = Window(begin.first, begin.start, finish.last, finish.end)
    records = tuple(records)
    checked = locate(
        records,
        selection,
        {i: (0, lines[i]) for i in range(area.first, area.last + 1)},
        prepared.edition.catalog,
        area,
        prepared,
    )
    validate({}, checked)
    return Group(area, records), tuple(
        records[i].number for i, pending in events.items() if pending
    )
