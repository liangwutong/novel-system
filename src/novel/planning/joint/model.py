"""H04. All quantities are integers on explicitly chosen clocks, never inferred dates."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256

from novel.core.material.model import check
from novel.planning.actions import ResultRef
from novel.planning.bounds import Interval, Problem, apply_lengths, lengths
from novel.planning.resources import Allocation, Resources
from novel.planning.resources import verify as verify_resources
from novel.prompts.compile.model import canonical

Route = tuple[int, int]  # owner, one-based alternative
AXES = ("chapter", "order", "day", "finish", "known", "reveal")


@dataclass(frozen=True)
class Event:
    action: int
    volume: int | None = None
    first: bool = False
    when: Route | None = None
    day: Interval = Interval()
    duration: Interval = Interval(0, 0)
    known: Interval = Interval()
    reveal: Interval = Interval(1)
    order: Interval = Interval(1)


@dataclass(frozen=True)
class Gap:
    axis: str
    lhs: int
    rhs: int
    low: int | None
    high: int | None
    source: str
    when: Route | None = None
    record: int | None = None


@dataclass(frozen=True)
class Terms:
    events: tuple[Event, ...] = ()
    gaps: tuple[Gap, ...] = ()
    chapters: Interval | None = None
    chosen: tuple[Route, ...] = ()
    chosen_ends: tuple[int, ...] = ()
    unavailable: tuple[Route, ...] = ()
    proved: tuple[tuple[int, int, int], ...] = ()
    excluded: tuple[tuple[int, int, int], ...] = ()
    resources: Resources | None = None


@dataclass(frozen=True)
class Point:
    active: bool
    route: int
    chapter: int
    order: int
    day: int
    finish: int
    known: int
    reveal: int


@dataclass(frozen=True)
class Witness:
    words: tuple[int, ...]
    ends: tuple[int, ...]
    events: tuple[Point, ...]
    allocation: Allocation | None = None


def stamp(p, t):
    fields = asdict(t)
    if t.resources is None:
        del fields["resources"]  # Keep the original H04 receipt stable.
    return sha256(canonical([p.fingerprint, fields]).encode()).hexdigest()


@dataclass(frozen=True)
class Result:
    status: str
    fingerprint: str
    witness: Witness | None = None
    return_to: str | None = None
    reasons: tuple[str, ...] = ()

    def current(self, p, t):
        return (
            self.status == "可行" and self.witness is not None and self.fingerprint == stamp(p, t)
        )


@dataclass
class Instance:
    p: Problem
    terms: Terms
    events: dict
    routes: dict
    disabled: set
    unresolved: set
    required: set
    precedes: list
    gaps: list
    count: Interval
    cap: int
    temporary: bool
    tick_max: int


def estimate(p, ends):
    """Generate the soft forecast only after the chapter partition is known."""
    layout = p.layout
    if not layout.fixed:
        n = ends[-1]
        extra = max(0, n - len(layout.chapters))
        slots = layout.chapters[:n] + (Interval(),) * extra
        layout = replace(layout, ends=ends, chapters=slots, fixed=True)
        if extra and p.length_rules:
            layout = apply_lengths(layout, {rule.owner: rule for rule in p.length_rules})
    return lengths(layout, locked=p.locked, candidate=p.candidate)


def _anchors(graph, p):
    """Resolve only the landing explicitly selected or unique in this proposal."""
    placed = dict(p.placements)
    records = {r.id: r for r in graph.memory.records}
    required = set()
    missing = []
    free = ("未说明", "无", "无条件")

    def landing(record):
        if record is None:
            return 0
        options = graph.by_record.get(record, ())
        return placed.get(record, options[0] if len(options) == 1 else None)

    for n in graph.requirements:
        r = records[n]
        if r.state != "待办" or r.activation not in free:
            continue
        action = landing(n)
        if action is not None:
            required.add(action)
        elif any(i in graph.by_record.get(n, ()) for i in graph.actions):
            missing.append(f"待核落点:{n}")
    # An incoming label never suffices to validate a translated time constraint.
    # Only a verified, unconditional rule with a known unit is translated here.
    spans = {(s.record, s.source): s for s in p.spans}
    strict = []
    temporal = []
    handled = set()
    clocks = {
        "故事时间": "day",
        "故事日": "day",
        "发生日": "day",
        "知情日": "known",
        "读者获知": "reveal",
        "披露章位": "reveal",
    }
    for r in graph.memory.conditions:
        tag = f"记录{r.owner}关联{r.position}"
        if r.pending or records[r.owner].state in ("参考", "已替代", "待证"):
            continue
        if r.activation not in free or records[r.owner].activation not in free:
            continue
        lhs, rhs = landing(r.lhs), landing(r.rhs)
        if lhs is None or rhs is None:
            continue
        span = spans.get((r.owner, tag))
        if span and r.relation == "先于" and r.anchor in ("叙述章位", "章位", "全书章位"):
            if (span.lhs, span.rhs) == (lhs, rhs):
                strict.append((lhs, rhs, None))
        if tag not in p.coupled:
            continue
        axis = clocks.get(r.anchor)
        units = ("章", "章位") if axis == "reveal" else ("天", "日", "故事日")
        if axis and r.unit in units and r.relation in ("先于", "取值", "差值"):
            low, high = (None, -1) if r.relation == "先于" else (r.low, r.high)
            temporal.append(Gap(axis, lhs, rhs, low, high, tag, record=r.owner))
            handled.add(tag)
            required.update(i for i in (lhs, rhs) if i)
    return required, missing, strict, temporal, handled


def instance(graph, p, t, scale=1):
    spec = p.layout
    check(
        p.digest == graph.digest
        and p.version == graph.version
        and p.snapshot.book_id == graph.snapshot.book_id,
        "wrong_plan",
    )
    overrides = {e.action: e for e in t.events}
    check(
        len(overrides) == len(t.events) and overrides.keys() <= graph.actions.keys(), "bad_events"
    )
    events = {i: overrides.get(i, Event(i)) for i in graph.actions}
    paths = {i: len(items) for i, items in graph.routes.items()}
    options = {(a, i) for a, n in paths.items() for i in range(1, n + 1)}
    disabled = set(t.unavailable)
    check(disabled | set(t.chosen) <= options and len(dict(t.chosen)) == len(t.chosen), "bad_route")
    check(not t.chosen_ends or len(t.chosen_ends) == len(spec.ends), "bad_ends")
    check(not set(t.proved) & set(t.excluded), "conflicting_evidence")
    unknown = set()
    required, unmapped, strict, temporal, handled = _anchors(graph, p)
    handled.add("卷界未固定")
    for i, e in events.items():
        check(e.volume is None or 1 <= e.volume <= len(spec.ends), "bad_volume")
        check(not e.first or e.volume, "first_requires_volume")
        check(e.when is None or (e.when in options and e.when[0] != i), "bad_trigger")
    # A cycle of optional gates could justify itself without any mandatory action.
    for i in events:
        seen = set()
        while events[i].when:
            check(i not in seen, "activation_cycle")
            seen.add(i)
            i = events[i].when[0]
    precedes = strict + [(a, b, None) for a, b in graph.before.items()]
    pending = {r.id for r in graph.memory.records if r.state == "待办"}
    placed = dict(p.placements)
    for i, paths_of_action in graph.routes.items():
        if len(paths_of_action) > 1:
            handled.add(f"替代路线:{i}")
        for k, deps in enumerate(paths_of_action, 1):
            for pos, dep in enumerate(deps, 1):
                key = (i, k, pos)
                source = dep.source
                if key in t.excluded:
                    disabled.add((i, k))
                need = dep.condition != "无"
                if need:
                    handled.add(f"使用条件:{i}")
                if isinstance(source, ResultRef):
                    if source.version == graph.version:
                        precedes.append((source.action, i, (i, k)))
                    else:
                        handled.add(f"跨版前提:{i}")
                        need = True
                elif source in pending:
                    assigned = graph.by_record.get(source, ())
                    origin = placed.get(source, assigned[0] if len(assigned) == 1 else None)
                    if origin is None:
                        need = True
                    else:
                        precedes.append((origin, i, (i, k)))
                if need and key not in t.proved:
                    unknown.add((i, k))
    gaps = temporal + list(t.gaps)
    for gap in gaps:
        check(
            gap.axis in AXES
            and gap.lhs in events
            and (not gap.rhs or gap.rhs in events)
            and gap.source.strip(),
            "invalid_axis",
        )
        check(gap.when is None or gap.when in options, "bad_trigger")

    for s in p.spans:
        if s.condition not in ("无", "无条件", "未说明"):
            if any(
                g.axis == "chapter"
                and g.when
                and (g.lhs, g.rhs, g.low, g.high, g.source, g.record)
                == (s.lhs, s.rhs, s.low, s.high, s.source, s.record)
                for g in t.gaps
            ):
                handled.add("条件边:" + s.source)
            continue
        # The initial D08 horizon is provisional only when an open count is explicit.
        if s.source == "待写范围" and s.record is None and t.chapters is not None:
            continue
        gaps.append(Gap("chapter", s.lhs, s.rhs, s.low, s.high, s.source, record=s.record))
    missing = (*p.missing, *unmapped, *(v for v in p.coupled if v not in handled))
    if missing:
        return None, missing
    n = len(spec.chapters)
    count = t.chapters or Interval(n, n)
    check(not spec.fixed or count == Interval(n, n), "fixed_extent")
    cap = count.high
    temporary = cap is None
    cap = max(n, count.low) * scale if temporary else max(1, cap)
    check(cap <= 100000, "chapter_domain_overflow")
    # A simple path bounds the least nonnegative solution of each difference system.
    tick = 1 + len(events) + sum(max(abs(g.low or 0), abs(g.high or 0)) for g in gaps)
    for e in events.values():
        tick += sum(max(v.low, v.high or 0) for v in (e.day, e.known, e.duration, e.order))
    if t.resources:
        tick += t.resources.validate(events, options)
    check(tick < 2**58, "invalid_integer_domain")
    return Instance(
        p,
        t,
        events,
        paths,
        disabled,
        unknown - disabled,
        required,
        precedes,
        gaps,
        count,
        cap,
        temporary,
        tick,
    ), ()


def enacted(when, points):
    return when is None or (points[when[0] - 1].active and points[when[0] - 1].route == when[1])


def verify(graph, p, terms, w):
    x, _ = instance(graph, p, terms, 2)
    if x is None or not isinstance(w, Witness):
        return False
    return valid(x, w)


def valid(x, w):
    p, t = x.p, x.terms
    spec = p.layout
    words, ends, points = w.words, w.ends, w.events
    n = len(words)
    if (
        not x.count.contains(n)
        or len(ends) != len(spec.ends)
        or ends[-1] != n
        or len(points) != len(x.events)
        or (t.chosen_ends and ends != t.chosen_ends)
        or (spec.fixed and ends != spec.ends)
    ):
        return False
    prefix = p.locked + (() if p.candidate is None else (p.candidate,))
    if words[: len(prefix)] != prefix:
        return False
    if any(type(v) is not int or v < 0 for v in words):
        return False
    prev = 0
    for old, end in zip(spec.ends, ends, strict=True):
        if (
            type(end) is not int
            or not prev < end <= n
            or (old <= len(p.locked) and end != old)
            or (old > len(p.locked) and end <= len(p.locked))
        ):
            return False
        prev = end
    requested = dict(t.chosen)
    actual = dict(p.actual)
    for i, e in x.events.items():
        a = points[i - 1]
        if type(a.active) is not bool or any(
            type(getattr(a, k)) is not int for k in (*AXES, "route")
        ):
            return False
        if a.active != enacted(e.when, points):
            return False
        if not a.active:
            if (
                i in x.required
                or i in actual
                or i in requested
                or a != Point(False, 0, 0, 0, 0, 0, 0, 0)
            ):
                return False
            continue
        if a.route not in (range(1, x.routes[i] + 1) if x.routes[i] else (0,)):
            return False
        if (i, a.route) in x.disabled | x.unresolved or requested.get(i, a.route) != a.route:
            return False
        if (
            not 1 <= a.chapter <= n
            or (i not in actual and a.chapter <= len(prefix))
            or actual.get(i, a.chapter) != a.chapter
        ):
            return False
        if e.volume:
            start = 1 if e.volume == 1 else ends[e.volume - 2] + 1
            if not start <= a.chapter <= ends[e.volume - 1] or (e.first and a.chapter != start):
                return False
        if not (
            e.day.contains(a.day)
            and e.duration.contains(a.finish - a.day)
            and e.order.contains(a.order)
            and e.known.contains(a.known)
            and e.reveal.contains(a.reveal)
            and 1 <= a.reveal <= n
            and a.order >= 1
        ):
            return False
    for a, b, when in x.precedes:
        before, after = points[a - 1], points[b - 1]
        if not enacted(when, points) or (when is None and not before.active):
            continue
        if not (
            before.active
            and after.active
            and (before.chapter, before.order) < (after.chapter, after.order)
        ):
            return False
    for gap in x.gaps:
        left = points[gap.lhs - 1]
        if not left.active or not enacted(gap.when, points):
            continue
        if t.resources and t.resources.unaligned(gap):
            return False
        if gap.rhs and not points[gap.rhs - 1].active:
            return False
        diff = getattr(left, gap.axis) - (getattr(points[gap.rhs - 1], gap.axis) if gap.rhs else 0)
        if (gap.low is not None and diff < gap.low) or (gap.high is not None and diff > gap.high):
            return False
    if t.resources is None:
        return w.allocation is None
    return verify_resources(t.resources, points, w.allocation)
