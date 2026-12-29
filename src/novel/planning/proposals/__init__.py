"""A branch exists only for one genuinely open decision in the current volume."""

from itertools import combinations

from novel.planning.actions import ResultRef


def select(graph, eligible):
    # A deadline may increase impact but never supplies a second line of actual evidence.
    users = {n: set() for n in graph.actions}
    for ref, edges in graph.reverse.items():
        if isinstance(ref, ResultRef) and ref.version == graph.version:
            users[ref.action].update(n for n, *_ in edges)
    following = {n: set(v) for n, v in users.items()}
    for n, m in graph.before.items():
        following[n].add(m)
    for n in reversed(graph.order):
        for target in tuple(following[n]):
            following[n].update(following[target])

    def independent(ids, different=False):
        return any(
            a not in following[b]
            and b not in following[a]
            and (not different or set(graph.actions[a].执行者).isdisjoint(graph.actions[b].执行者))
            for a, b in combinations(ids, 2)
        )

    def key(n):
        change = graph.actions[n].可改范围
        if change.可变处 in ("无", "未说明", "待证") or not (
            change.办法 or change.对象 or change.执行者
        ):
            return False
        if change.类别 != "普通" or independent(users[n]):
            return True
        return any(
            independent(
                {
                    d.source.action
                    for d in route
                    if isinstance(d.source, ResultRef) and d.source.version == graph.version
                },
                True,
            )
            for route in graph.routes[n]
        )

    return max((n for n in eligible if key(n)), key=lambda n: (len(following[n]), -n), default=None)
