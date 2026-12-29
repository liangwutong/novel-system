"""OR-Tools constraints and the separate integer witness check share only the input data."""

from ortools.sat.python import cp_model as cp

from novel.planning import resources

from .model import AXES, Point, Witness, estimate


def _limit(model, v, bounds, active=True):
    model.add(v >= bounds.low).only_enforce_if(active)
    if bounds.high is not None:
        model.add(v <= bounds.high).only_enforce_if(active)


def _chapters(m, x):
    p = x.p
    spec = p.layout
    count = m.new_int_var(1, x.cap, "chapters")
    _limit(m, count, x.count)
    m.add(count >= len(p.locked) + int(p.candidate is not None))
    ends = [0]
    for k, old in enumerate(spec.ends):
        end = m.new_int_var(1, x.cap, f"end{k + 1}")
        m.add(end > ends[-1])
        if spec.fixed or old <= len(p.locked):
            m.add(end == old)
        else:
            m.add(end > len(p.locked))
        if x.terms.chosen_ends:
            m.add(end == x.terms.chosen_ends[k])
        ends.append(end)
    m.add(ends[-1] == count)
    return count, ends


def _actions(m, x, count, ends, *, optimistic):
    on = {i: m.new_bool_var(f"act{i}") for i in x.events}
    selected = {
        (i, k): m.new_bool_var(f"path{i}_{k}") for i, n in x.routes.items() for k in range(1, n + 1)
    }
    for route in x.terms.chosen:
        m.add(selected[route] == 1)
    for route in x.disabled | (set() if optimistic else x.unresolved):
        m.add(selected[route] == 0)
    points = {}
    actual = dict(x.p.actual)
    after = len(x.p.locked) + int(x.p.candidate is not None)
    for i, e in x.events.items():
        active = on[i]
        if i in x.required:
            m.add(active == 1)
        m.add(active == (selected[e.when] if e.when else 1))
        options = [selected[i, k] for k in range(1, x.routes[i] + 1)]
        if options:
            m.add(sum(options) == active)
        route = sum(k * lit for k, lit in enumerate(options, 1))
        v = {
            key: m.new_int_var(
                0, x.cap if key in ("chapter", "reveal") else x.tick_max, f"{key}{i}"
            )
            for key in AXES
        }
        for value in v.values():
            m.add(value == 0).only_enforce_if(~active)
        ch = v["chapter"]
        if i in actual:
            m.add(active == 1)
            m.add(ch == actual[i])
        else:
            m.add(ch > after).only_enforce_if(active)
        m.add(ch <= count)
        m.add(v["order"] >= active)
        m.add(v["reveal"] >= active)
        m.add(v["reveal"] <= count)
        if e.volume:
            lo, hi = ends[e.volume - 1 : e.volume + 1]
            m.add(ch > lo).only_enforce_if(active)
            m.add(ch <= hi).only_enforce_if(active)
            if e.first:
                m.add(ch == lo + 1).only_enforce_if(active)
        for key in ("day", "order", "known", "reveal"):
            _limit(m, v[key], getattr(e, key), active)
        _limit(m, v["finish"] - v["day"], e.duration, active)
        points[i] = Point(active, route, **v)
    for n, (a, b, route) in enumerate(x.precedes):
        when = selected[route] if route else on[a]
        m.add(on[a] == 1).only_enforce_if(when)
        m.add(on[b] == 1).only_enforce_if(when)
        before, after = points[a], points[b]
        same = m.new_bool_var(f"same{n}")
        m.add(before.chapter < after.chapter).only_enforce_if(when, ~same)
        m.add(before.chapter == after.chapter).only_enforce_if(when, same)
        m.add(before.order < after.order).only_enforce_if(when, same)
    for gap in x.gaps:
        guards = [on[gap.lhs]]
        if gap.when:
            guards.append(selected[gap.when])
        diff = getattr(points[gap.lhs], gap.axis)
        if gap.rhs:
            m.add(on[gap.rhs] == 1).only_enforce_if(guards)
            diff -= getattr(points[gap.rhs], gap.axis)
        if x.terms.resources and x.terms.resources.unaligned(gap):
            if not optimistic:
                m.add_bool_or([]).only_enforce_if(guards)
            continue
        if gap.low is not None:
            m.add(diff >= gap.low).only_enforce_if(guards)
        if gap.high is not None:
            m.add(diff <= gap.high).only_enforce_if(guards)
    return points, selected


def attempt(x, seconds, previous, *, optimistic=False):
    m = cp.CpModel()
    count, ends = _chapters(m, x)
    points, selected = _actions(m, x, count, ends, optimistic=optimistic)
    spec = x.terms.resources
    if spec:
        variables = resources.attach(m, x, points, selected, optimistic)
    if previous:
        for var, val in zip(ends[1:], previous.ends, strict=False):
            m.add_hint(var, val)
        for v, old in zip(points.values(), previous.events, strict=False):
            m.add_hint(v.chapter, old.chapter)
    err = m.validate()
    if err:
        raise ValueError("invalid_joint_domain: " + err[:180])
    solver = cp.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 1
    status = solver.solve(m)
    if status == cp.INFEASIBLE:
        return "无解", None
    if status == cp.UNKNOWN:
        return "待算", None
    if status not in (cp.FEASIBLE, cp.OPTIMAL):
        raise ValueError("invalid_joint_model")
    if optimistic:
        return "待算", None
    val = solver.value
    solved = tuple(map(val, ends[1:]))
    return "可行", Witness(
        estimate(x.p, solved).witness,
        solved,
        tuple(
            Point(bool(val(a.active)), val(a.route), *(val(getattr(a, k)) for k in AXES))
            for a in points.values()
        ),
        resources.allocation(spec, variables, val) if spec else None,
    )
