"""Attach occupancy, adjacency and stock constraints to the existing CP-SAT model."""

from collections import defaultdict

from novel.core.material.model import check

from .model import Allocation, Leg


def _circuit(m, name, users, s, rows, optimistic):
    # A dummy node joins the ends of exactly one path. Skipped uses loop on themselves.
    empty = m.new_bool_var("")
    arcs = [(0, 0, empty)]
    present = [row[1] for row in users]
    m.add(sum(present) == 0).only_enforce_if(empty)
    m.add(sum(present) > 0).only_enforce_if(~empty)
    roads = defaultdict(list)
    for k, r in enumerate(s.roads, 1):
        if r.carrier == name:
            roads[r.origin, r.destination].append((k, r))
    for i, (a, active, _, release, _) in enumerate(users, 1):
        arcs.extend(((i, i, ~active), (0, i, m.new_bool_var("")), (i, 0, m.new_bool_var(""))))
        for j, (b, _, start, _, _) in enumerate(users, 1):
            if i == j:
                continue
            left, right = s.uses[a - 1], s.uses[b - 1]
            links = roads[left.site, right.site]
            if not links and left.site == right.site:
                links = ((0, None),)
            for k, r in links:
                if r and (r.allowed is False or (not optimistic and r.allowed is None)):
                    continue
                length = 0 if not r else r.delay(optimistic)
                if length is None:
                    continue
                on = m.new_bool_var("")
                arcs.append((i, j, on))
                # The earliest permitted departure dominates all later departures.
                ready = release + (r.wait if r else 0)
                if r and r.window.high is not None:
                    m.add(ready <= r.window.high).only_enforce_if(on)
                m.add(start >= ready + length + right.prepare).only_enforce_if(on)
                if r:
                    m.add(start >= r.window.low + length + right.prepare).only_enforce_if(on)
                rows.append((on, a, b, k, ready, length))
    m.add_circuit(arcs)


def _same_clock(m, groups, optimistic):
    if not optimistic and len(groups) > 1:
        used = []
        for active in groups.values():
            seen = m.new_bool_var("")
            m.add_max_equality(seen, active)
            used.append(seen)
        m.add_at_most_one(used)


def _usage(m, s, points, selected, clocks, maximum, optimistic):
    users = defaultdict(list)
    choices = []
    for i, u in enumerate(s.uses, 1):
        base = points[u.action].day if u.action else 0
        start = base + u.start
        release = points[u.action].finish if u.release is None else base + u.release
        end = release if u.end is None else base + u.end
        choices.append(
            {k: m.new_bool_var("") for k in u.options if optimistic or k not in u.pending}
        )
        on = m.new_bool_var("")
        triggers = [points[u.action].active] if u.action else []
        if u.when:
            triggers.append(selected[u.when])
        if triggers:
            m.add_min_equality(on, triggers)
        else:
            m.add(on == 1)
        m.add(sum(choices[-1].values()) == on)
        m.add(start <= end).only_enforce_if(on)
        m.add(end <= release).only_enforce_if(on)
        if u.action:
            m.add(end <= points[u.action].finish).only_enforce_if(on)
        for k, present in choices[-1].items():
            size = m.new_int_var(0, maximum, "")
            interval = m.new_optional_interval_var(start, size, release, present, "")
            users[k].append((i, present, start, release, interval))
    rows = []
    for pool in s.pools:
        by_clock = defaultdict(list)
        for row in users[pool.name]:
            by_clock[clocks.get(s.uses[row[0] - 1].action)].append(row)
        _same_clock(m, {k: [r[1] for r in group] for k, group in by_clock.items()}, optimistic)
        for group in by_clock.values():
            intervals = [r[-1] for r in group]
            if pool.capacity is None:
                for i, present, *_ in group:
                    if s.uses[i - 1].quantity != 1:
                        m.add(present == 0)
                m.add_no_overlap(intervals)
                _circuit(m, pool.name, group, s, rows, optimistic)
            else:
                capacity = pool.capacity.high if optimistic else pool.capacity.low
                if capacity is not None:
                    m.add_cumulative(
                        intervals, [s.uses[r[0] - 1].quantity for r in group], capacity
                    )
    for a, b, k in s.chosen:
        if not optimistic or clocks.get(s.uses[a - 1].action) == clocks.get(s.uses[b - 1].action):
            m.add(sum(row[0] for row in rows if row[1:4] == (a, b, k)) == 1)
    return choices, rows


def attach(m, x, points, selected, optimistic):
    s = x.terms.resources
    clocks = s.clocks_by_event()

    def time(at):
        return getattr(points[at.action], at.axis)

    def link(a, b, road, on):
        delay = road.delay(optimistic)
        m.add(points[a.action].active == 1).only_enforce_if(on)
        m.add(points[b.action].active == 1).only_enforce_if(on)
        if road.allowed is False or (not optimistic and (road.allowed is None or delay is None)):
            m.add(on == 0)
            return
        m.add(time(a) >= road.window.low).only_enforce_if(on)
        if road.window.high is not None:
            m.add(time(a) <= road.window.high).only_enforce_if(on)
        if clocks.get(a.action) == clocks.get(b.action):
            m.add(
                time(b) >= time(a) + max(delay + road.wait, int(a.order > b.order))
            ).only_enforce_if(on)
        elif not optimistic:
            m.add(on == 0)

    for msg in s.messages:
        on = points[msg.learned.action].active
        if msg.received is False or (msg.received is None and not optimistic):
            m.add(on == 0)
        link(msg.sent, msg.learned, msg.road, on)
        m.add(points[msg.sent.action].known <= time(msg.sent)).only_enforce_if(on)
        m.add(time(msg.learned) <= points[msg.learned.action].day).only_enforce_if(on)

    # Reservoir bounds check every prefix, even when the solver reorders actions.
    # At one timestamp/order, withdrawals must be possible before any new credit.
    entries = defaultdict(list)
    for f in s.flows:
        on = points[f.at.action].active
        if f.road:
            link(f.at, f.usable, f.road, on)
        if f.debit:
            cost = f.amount.low if optimistic else f.amount.high
            if cost is None:
                m.add(on == 0)
            elif cost:
                entries[f.debit].append((f.at, -cost, on))
        if f.credit:
            gain = f.amount.high if optimistic else f.amount.low
            if gain != 0:
                entries[f.credit].append((f.usable or f.at, gain, on))
    for k, items in entries.items():
        initial = s.stocks[k - 1].initial
        amount = initial.high if optimistic else initial.low
        groups = defaultdict(list)
        for at, _, on in items:
            groups[clocks.get(at.action)].append(on)
        _same_clock(m, groups, optimistic)
        if amount is None or (optimistic and len(groups) > 1):
            continue
        # For an open upper bound the most generous useful gain is the sum
        # of all withdrawals. A later grant still cannot repair an earlier deficit.
        if optimistic and any(v is None for _, v, _ in items):
            needed = sum(-v for _, v, _ in items if v is not None and v < 0)
            if not needed:
                continue
            items = [(at, needed if v is None else v, on) for at, v, on in items]
        scale = 2 * (1 + max(a.order for a, _, _ in items))
        check(
            (x.tick_max + 1) * scale < 2**61 and amount + sum(abs(v) for _, v, _ in items) < 2**61,
            "stock_overflow",
        )
        m.add_reservoir_constraint_with_active(
            [time(a) * scale + 2 * a.order + int(v > 0) for a, v, _ in items],
            [v for _, v, _ in items],
            [on for _, _, on in items],
            -amount,
            sum(max(0, v) for _, v, _ in items),
        )
    return _usage(m, s, points, selected, clocks, x.tick_max, optimistic)


def allocation(s, variables, value):
    choices, rows = variables
    assigned = tuple(next((k for k, p in d.items() if value(p)), None) for d in choices)
    legs = []
    for on, a, b, k, ready, length in rows:
        if value(on):
            departure = max(value(ready), s.roads[k - 1].window.low if k else 0)
            legs.append(Leg(a, b, k, departure, departure + length))
    return Allocation(assigned, tuple(sorted(legs)))
