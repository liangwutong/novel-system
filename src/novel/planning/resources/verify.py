"""Recompute the proposed assignment using only immutable inputs and integer arithmetic."""

from collections import defaultdict

from .model import Allocation, Leg


def _uses(s, p, w, clocks):
    if not isinstance(w, Allocation) or len(w.assigned) != len(s.uses):
        return False
    pools = {r.name: r.capacity for r in s.pools}
    active = defaultdict(dict)
    for i, (u, name) in enumerate(zip(s.uses, w.assigned, strict=True), 1):
        needed = not u.action or p[u.action].active
        if u.when:
            a, k = u.when
            needed = needed and p[a].active and p[a].route == k
        if not needed:
            if name is not None:
                return False
            continue
        if name not in u.options or name in u.pending:
            return False
        base = p[u.action].day if u.action else 0
        start = base + u.start
        release = p[u.action].finish if u.release is None else base + u.release
        end = release if u.end is None else base + u.end
        if not start <= end <= release or (u.action and end > p[u.action].finish):
            return False
        active[name][i] = (start, release)

    successors = {}
    incoming = set()
    chosen = set(s.chosen)
    for leg in w.legs:
        if not isinstance(leg, Leg):
            return False
        a, b, k = leg.before, leg.after, leg.road
        if not (
            all(type(n) is int for n in (a, b, k, leg.departure, leg.arrival))
            and 1 <= a <= len(s.uses)
            and 1 <= b <= len(s.uses)
            and 0 <= k <= len(s.roads)
        ):
            return False
        name = w.assigned[a - 1]
        if (
            not name
            or name != w.assigned[b - 1]
            or pools[name] is not None
            or a in successors
            or b in incoming
        ):
            return False
        successors[a] = b
        incoming.add(b)
        chosen.discard((a, b, k))
        u, v = s.uses[a - 1], s.uses[b - 1]
        departure = active[name][a][1]
        length = 0
        if k:
            r = s.roads[k - 1]
            if not r.allowed or (r.carrier, r.origin, r.destination) != (name, u.site, v.site):
                return False
            departure = max(r.window.low, departure + r.wait)
            length = r.delay(False)
            if not r.window.contains(departure) or length is None:
                return False
        elif u.site != v.site or any(
            (r.carrier, r.origin, r.destination) == (name, u.site, v.site) for r in s.roads
        ):
            return False
        if (
            leg.departure != departure
            or leg.arrival != departure + length
            or leg.arrival + v.prepare > active[name][b][0]
        ):
            return False
    if chosen:
        return False
    for name, uses in active.items():
        if len({clocks.get(s.uses[i - 1].action) for i in uses}) > 1:
            return False
        if pools[name] is None:
            first = uses.keys() - incoming
            if len(first) != 1 or any(s.uses[i - 1].quantity != 1 for i in uses):
                return False
            seen = set()
            i = first.pop()
            while i and i not in seen:
                seen.add(i)
                i = successors.get(i)
            if i or seen != uses.keys():
                return False
        else:
            changes = defaultdict(int)
            for i, (a, b) in uses.items():
                changes[a] += s.uses[i - 1].quantity
                changes[b] -= s.uses[i - 1].quantity
            total = 0
            for at in sorted(changes):
                total += changes[at]
                if total > pools[name].low:
                    return False
    return True


def verify(s, events, w):
    p = dict(enumerate(events, 1))
    clocks = s.clocks_by_event()
    if not _uses(s, p, w, clocks):
        return False

    def time(a):
        return getattr(p[a.action], a.axis)

    def connected(a, b, r):
        length = r.delay(False)
        return (
            p[a.action].active
            and p[b.action].active
            and r.allowed
            and length is not None
            and clocks.get(a.action) == clocks.get(b.action)
            and r.window.contains(time(a))
            and time(a) + r.wait + length <= time(b)
            and (time(a), a.order) <= (time(b), b.order)
        )

    for m in s.messages:
        if p[m.learned.action].active and not (
            m.received
            and connected(m.sent, m.learned, m.road)
            and p[m.sent.action].known <= time(m.sent)
            and time(m.learned) <= p[m.learned.action].day
        ):
            return False

    ledger = defaultdict(list)
    for f in s.flows:
        if not p[f.at.action].active:
            continue
        if f.road and not connected(f.at, f.usable, f.road):
            return False
        if f.debit:
            if f.amount.high is None:
                return False
            if f.amount.high:
                ledger[f.debit].append((f.at, -f.amount.high))
        if f.credit and f.amount.low:
            ledger[f.credit].append((f.usable or f.at, f.amount.low))
    for k, changes in ledger.items():
        if len({clocks.get(t.action) for t, _ in changes}) > 1:
            return False
        balance = s.stocks[k - 1].initial.low
        for _, _, delta in sorted((time(t), t.order, delta) for t, delta in changes):
            balance += delta
            if balance < 0:
                return False
    return True
