"""H05. All indexes are one-based. Preserve the evidence bundle in the trial digest."""

from dataclasses import dataclass

from novel.core.material.model import check, number
from novel.planning.bounds import Interval


@dataclass(frozen=True)
class Clock:
    action: int
    component: str
    original: str
    calendar: str
    precision: str
    unit: str = "刻度"
    offset: int = 0
    relative_to: int = 0
    stride: int = 1

    def ticks(self, bounds, *, duration=False):
        """Exact conversion into the common clock; preserve an open right bound."""
        number(self.stride, 1)
        origin = 0 if duration else self.offset
        high = None if bounds.high is None else origin + bounds.high * self.stride
        return Interval(origin + bounds.low * self.stride, high)


@dataclass(frozen=True)
class Pool:
    name: str
    capacity: Interval | None = None  # None denotes an individually tracked reusable item.


@dataclass(frozen=True)
class Use:
    action: int  # 0 for an absolute reserved interval
    options: tuple[str, ...]
    site: str
    start: int = 0
    end: int | None = None
    release: int | None = None
    prepare: int = 0
    quantity: int = 1
    pending: tuple[str, ...] = ()
    when: tuple[int, int] | None = None


@dataclass(frozen=True)
class Road:
    carrier: str
    origin: str
    destination: str
    duration: Interval
    window: Interval = Interval()
    wait: int = 0
    allowed: bool | None = True
    flexible: bool = False

    def delay(self, optimistic):
        return self.duration.low if optimistic or self.flexible else self.duration.high


@dataclass(frozen=True)
class At:
    action: int
    axis: str = "day"
    order: int = 0


@dataclass(frozen=True)
class Message:
    version: str
    sent: At
    learned: At
    road: Road
    received: bool | None


@dataclass(frozen=True)
class Stock:
    batch: str
    site: str
    unit: str
    initial: Interval


@dataclass(frozen=True)
class Flow:
    debit: int | None
    credit: int | None
    amount: Interval
    at: At
    usable: At | None = None
    road: Road | None = None


@dataclass(frozen=True, order=True)
class Leg:
    before: int
    after: int
    road: int  # 0 denotes a same-site handover
    departure: int
    arrival: int


@dataclass(frozen=True)
class Allocation:
    assigned: tuple[str | None, ...]
    legs: tuple[Leg, ...]


@dataclass(frozen=True)
class Resources:
    stage: str
    source: str
    pools: tuple[Pool, ...] = ()
    uses: tuple[Use, ...] = ()
    roads: tuple[Road, ...] = ()
    chosen: tuple[tuple[int, int, int], ...] = ()
    stocks: tuple[Stock, ...] = ()
    flows: tuple[Flow, ...] = ()
    messages: tuple[Message, ...] = ()
    clocks: tuple[Clock, ...] = ()

    def validate(self, events, options):
        check(
            self.stage in ("D09", "D10", "D12", "E08") and self.source.strip(),
            "bad_resource_source",
        )
        pools = {p.name: p for p in self.pools}
        check(len(pools) == len(self.pools) and all(k.strip() for k in pools), "bad_pool")
        for u in self.uses:
            check(
                (u.action in events or (not u.action and u.release is not None))
                and u.site.strip()
                and (u.when is None or u.when in options),
                "bad_use",
            )
            check(
                len(set(u.options)) == len(u.options)
                and set(u.pending) <= set(u.options) <= pools.keys(),
                "bad_qualification",
            )
            number(u.quantity, 1)
            for v in (u.start, u.end, u.release, u.prepare):
                if v is not None:
                    number(v)
        for a, b, k in self.chosen:
            check(
                1 <= a <= len(self.uses)
                and 1 <= b <= len(self.uses)
                and a != b
                and 1 <= k <= len(self.roads),
                "bad_handover",
            )
        for road in self.roads:
            check(road.carrier in pools and pools[road.carrier].capacity is None, "bad_carrier")
        keys = {(s.batch, s.site, s.unit) for s in self.stocks}
        check(
            len(keys) == len(self.stocks) and all(x.strip() for key in keys for x in key),
            "bad_stock",
        )
        at = []
        routes = list(self.roads)
        for f in self.flows:
            at.append(f.at)
            indexes = [i for i in (f.debit, f.credit) if i is not None]
            check(indexes and all(1 <= i <= len(self.stocks) for i in indexes), "bad_stock")
            if len(indexes) == 2:
                a, b = (self.stocks[i - 1] for i in indexes)
                check(
                    f.usable
                    and f.road
                    and a.batch == b.batch
                    and a.unit == b.unit
                    and (a.site, b.site) == (f.road.origin, f.road.destination),
                    "incompatible_stock",
                )
                at.append(f.usable)
                routes.append(f.road)
            else:
                check(f.usable is None and f.road is None, "bad_stock")
        for msg in self.messages:
            check(
                msg.version.strip()
                and msg.learned.axis == "known"
                and (msg.received is None or type(msg.received) is bool),
                "bad_message",
            )
            at.extend((msg.sent, msg.learned))
            routes.append(msg.road)
        for t in at:
            check(t.action in events and t.axis in ("day", "finish", "known"), "bad_moment")
            number(t.order)
        for road in routes:
            number(road.wait)
            check(
                road.carrier.strip()
                and road.origin.strip()
                and road.destination.strip()
                and (road.allowed is None or type(road.allowed) is bool)
                and type(road.flexible) is bool,
                "bad_road",
            )
        check(len({c.action for c in self.clocks}) == len(self.clocks), "duplicate_clock")
        for c in self.clocks:
            check(
                c.action in events
                and (not c.relative_to or c.relative_to in events)
                and all(
                    k.strip() for k in (c.original, c.calendar, c.precision, c.unit, c.component)
                ),
                "bad_clock",
            )
        # A single directed route may be needed at every consecutive handover.
        travel = max(
            (r.wait + r.window.low + (r.duration.high or r.duration.low) for r in routes), default=0
        )
        return (len(self.uses) + len(self.flows) + len(self.messages)) * travel + sum(
            u.start + (u.end or 0) + (u.release or 0) + u.prepare for u in self.uses
        )

    @property
    def uncertain(self):
        def unknown(bound):
            return bound.low != bound.high

        routes = (
            *self.roads,
            *(m.road for m in self.messages),
            *(f.road for f in self.flows if f.road),
        )
        return (
            any(u.pending for u in self.uses)
            or any(p.capacity and unknown(p.capacity) for p in self.pools)
            or any(m.received is None for m in self.messages)
            or any(r.allowed is None or (not r.flexible and unknown(r.duration)) for r in routes)
            or any(unknown(s.initial) for s in self.stocks)
            or any(unknown(f.amount) for f in self.flows)
            or bool(self.clocks)
        )

    def unaligned(self, gap):
        if not self.clocks or not gap.rhs or gap.axis not in ("day", "finish", "known"):
            return False
        components = self.clocks_by_event()
        return components.get(gap.lhs) != components.get(gap.rhs)

    def clocks_by_event(self):
        return {c.action: c.component for c in self.clocks}
