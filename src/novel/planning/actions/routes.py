"""Conjunctions stay intact from upper plan to use-time evidence."""

from novel.core.material.model import check


def refines(required, proposed):
    """Every offered route must imply a whole authorized route, including conditions.

    No groups means no prerequisite. A discharged upper group can be empty.
    """
    return not required or all(
        any(set(group).issubset(route) for group in required) for route in proposed or ((),)
    )


def choose(routes, available):
    """One-based in the signed graph. Zero denotes an unconditional action."""
    if not routes:
        return 0
    return next(
        (j for j, group in enumerate(routes, 1) if group and all(map(available, group))), None
    )


def select(plan, aliases, visible):
    """Plan a predecessor only in its approved order. E08 separately proves occurrence."""
    g = plan.graph
    order = {
        i: (n, i)
        for n, scene in enumerate(plan.proposal.场次与候选材料编号, 1)
        for i in g.actions
        if f"A{i}" in scene.候选材料号
    }
    selected = {}
    for i, routes in g.routes.items():
        if not routes or f"A{i}" not in aliases:
            continue

        def usable(dep, i=i):
            r = dep.source
            if dep.condition != "无":
                return False
            if isinstance(r, int):
                return r in visible
            return (
                r.version == g.version
                and r.book_id == g.snapshot.book_id
                and order[r.action] < order[i]
            )

        k = choose(routes, usable)
        check(k, "missing_premise")
        selected[i] = k
    return selected
