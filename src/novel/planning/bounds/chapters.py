"""Integer difference constraints. Retain the originating rule on both directed edges."""

from dataclasses import dataclass

from novel.core.material.model import check, number

from .lengths import Interval


@dataclass(frozen=True)
class Span:
    lhs: int
    rhs: int
    low: int | None
    high: int | None
    source: str
    record: int | None = None
    condition: str = "无"

    def __post_init__(self):
        number(self.lhs, 1)
        number(self.rhs)
        if self.record is not None:
            number(self.record, 1)
        for n in (self.low, self.high):
            if n is not None:
                check(type(n) is int and -(2**63) <= n < 2**63, "invalid_difference")
        check(self.source.strip() and self.condition.strip(), "missing_basis")


@dataclass(frozen=True)
class Edge:
    start: int
    end: int
    weight: int
    basis: Span


@dataclass(frozen=True)
class Schedule:
    windows: dict[int, Interval]
    cycle: tuple[Edge, ...] = ()

    @property
    def witness(self):
        return {n: v.low for n, v in self.windows.items()}

    @property
    def forced(self):
        return {n: v.low for n, v in self.windows.items() if v.low == v.high}


def _edges(n, rules):
    for s in rules:
        check(s.lhs <= n and s.rhs <= n, "unknown_action")
        if s.high is not None:
            yield Edge(s.rhs, s.lhs, s.high, s)
        if s.low is not None:
            yield Edge(s.lhs, s.rhs, -s.low, s)


def _relax(size, edges, *, detect=False):
    # Initial zeroes simulate a temporary source. For the two extremal searches only
    # node zero starts reachable. Never treat an open bound as a finite constant.
    distance = [0] * size if detect else [0] + [None] * (size - 1)
    previous = {}
    for _ in range(size):
        last = None
        for e in edges:
            a, b = distance[e.start], distance[e.end]
            if a is not None and (b is None or a + e.weight < b):
                distance[e.end] = a + e.weight
                previous[e.end] = e
                last = e.end
        if last is None:
            return distance, ()
    for _ in range(size):
        last = previous[last].start
    cycle = []
    current = last
    while True:
        link = previous[current]
        cycle.append(link)
        current = link.start
        if current == last:
            return distance, tuple(reversed(cycle))


def schedule(n, spans):
    number(n)
    rules = tuple(spans) + tuple(Span(i, 0, 1, None, "正章号") for i in range(1, n + 1))
    edges = tuple(_edges(n, rules))
    _, cycle = _relax(n + 1, edges, detect=True)
    if cycle:
        return Schedule({}, cycle)
    latest, _ = _relax(n + 1, edges)
    reversed_edges = tuple(Edge(e.end, e.start, e.weight, e.basis) for e in edges)
    earliest, _ = _relax(n + 1, reversed_edges)
    values = [-v for v in earliest]
    for s in rules:
        d = values[s.lhs] - values[s.rhs]
        check(
            (s.low is None or d >= s.low) and (s.high is None or d <= s.high),
            "bad_position_witness",
        )
    return Schedule({i: Interval(values[i], latest[i]) for i in range(1, n + 1)})
