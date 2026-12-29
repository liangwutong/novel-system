"""Derive direct users from immutable D07 graphs; no second mutable dependency table."""

from collections import defaultdict
from dataclasses import dataclass

from novel.core.material.model import check
from novel.planning.actions import ResultRef


@dataclass(frozen=True)
class Decision:
    status: str
    route: int | None = None


class Index:
    def __init__(self, graphs):
        self.graphs = {g.version: g for g in graphs}
        check(
            len(self.graphs) == len(graphs) and len({g.snapshot.book_id for g in graphs}) == 1,
            "wrong_impact_graph",
        )
        users = defaultdict(list)
        deadlines = defaultdict(list)
        by_party = defaultdict(set)
        self.dependencies = {}
        self.before = {}
        self.due = {}
        for v, g in self.graphs.items():
            for ref, items in g.reverse.items():
                if isinstance(ref, ResultRef):
                    check(
                        ref.version in self.graphs and ref in self.graphs[ref.version].outcomes,
                        "inactive_impact_result",
                    )
                for i, j, k in items:
                    point = (v, i, j, k)
                    self.dependencies[point] = g.routes[i][j - 1][k - 1]
                    users[ref].append(point)
            for i, z in g.before.items():
                self.before.setdefault((v, z), []).append((v, i))
            for i in reversed(g.order):
                if i in g.deadlines:
                    self.due[v, i] = g.deadlines[i]
                elif i in g.before and (v, g.before[i]) in self.due:
                    self.due[v, i] = self.due[v, g.before[i]]
            for i, a in g.actions.items():
                if (v, i) in self.due:
                    deadlines[self.due[v, i]].append((v, i))
                for p in (
                    *a.执行者,
                    *a.对象,
                    *(name for out in a.预期结果 for name in (*out.受众, *out.对象)),
                ):
                    by_party[p].add((v, i))
        self.users = {k: tuple(x) for k, x in users.items()}
        self.before = {k: tuple(x) for k, x in self.before.items()}
        self.deadlines = {k: tuple(x) for k, x in deadlines.items()}
        self.by_party = dict(by_party)

    def adjacent(self, key):
        """Directly neighbouring actions only. Keep citation edges apart from prerequisites."""
        v, i = key
        g = self.graphs[v]
        seen = set(self.before.get(key, ()))
        if i in g.before:
            seen.add((v, g.before[i]))
        for group in g.routes[i]:
            for dep in group:
                if isinstance(r := dep.source, ResultRef):
                    seen.add((r.version, r.action))
        for j in range(1, len(g.actions[i].预期结果) + 1):
            r = ResultRef(g.snapshot.book_id, v, i, j)
            seen.update(p[:2] for p in self.users.get(r, ()))
        return tuple(sorted(seen))


def decide(g, i, terms):
    """Select a whole proved alternative; never pool partial proof across routes."""
    if i in g.pending:
        return Decision("待证")
    if not g.routes[i]:
        return Decision("满足")
    states = []
    for j, group in enumerate(g.routes[i], 1):
        rows = [terms[g.version, i, j, k].status for k in range(1, len(group) + 1)]
        if all(s == "满足" for s in rows):
            return Decision("满足", j)
        if "失效" in rows:
            states.append("失效")
        elif "待证" in rows or "部分" in rows:
            states.append("待证")
        else:
            states.append("等待")
    if all(s == "失效" for s in states):
        return Decision("失效")
    return Decision("等待" if "等待" in states else "待证")
