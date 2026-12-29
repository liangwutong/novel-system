"""Trace a claim's provenance at one story time and one reading position."""

from dataclasses import dataclass
from graphlib import TopologicalSorter
from typing import Literal

from novel.core.material import Citation, Domain
from novel.core.material.model import check
from novel.planning.bounds import Interval
from novel.planning.resources import Road

STAGES = ("发出", "可能抵达", "实收", "读到", "理解", "采信")


@dataclass(frozen=True)
class Mark:
    day: int
    pin: Citation

    def position(self):
        end = self.pin.spans[-1]
        return self.pin.source.local_id, end.paragraph, end.end


@dataclass(frozen=True, repr=False)
class Proposition:
    key: str
    layer: Literal["观察", "解释", "推断", "责任"]
    actor: int
    text: str
    mark: Mark
    based: tuple[str, ...] = ()


@dataclass(frozen=True, repr=False)
class Relay:
    key: str
    parent: str
    sender: int
    receiver: int
    channel: Road
    sent: Mark
    received: Mark | None = None
    read: Mark | None = None
    understood: Mark | None = None
    accepted: Mark | None = None
    text: str = ""


@dataclass(frozen=True, repr=False)
class Version:
    layer: str
    actor: int
    text: str
    stages: dict[str, Mark]
    roots: frozenset
    path: str

    @property
    def stage(self):
        return next(reversed(self.stages))

    def learned(self):
        return self.stages.get("形成") or self.stages.get("读到")


@dataclass(frozen=True, repr=False)
class Trace:
    versions: dict[str, Version]

    def knows(self, key, actor, stage="读到"):
        v = self.versions.get(key)
        return bool(
            v
            and actor > 0
            and v.actor == actor
            and stage in ("实收", "读到", "理解", "采信")
            and (stage in v.stages or stage == "读到" and v.learned())
        )

    def independent(self, *keys):
        seen = set()
        for k in keys:
            v = self.versions.get(k)
            if not v or not v.learned() or not seen.isdisjoint(v.roots):
                return False
            seen.update(v.roots)
        return len(keys) > 1


def trace(records, day, cutoff):
    """Each stage needs its own evidence. A lost receipt does not disprove dispatch."""

    def visible(m):
        return m and m.day <= day and m.position() <= cutoff

    data = {}
    edges = {}
    for r in records:
        check(r.key not in data, "duplicate_version")
        data[r.key] = r
        edges[r.key] = r.based if isinstance(r, Proposition) else (r.parent,)
    out = {}
    for key in TopologicalSorter(edges).static_order():
        if key not in data or any(k not in out or not out[k].learned() for k in edges[key]):
            continue
        r = data[key]
        roots = frozenset().union(*(out[k].roots for k in edges[key]))
        if isinstance(r, Proposition):
            if not visible(r.mark) or any(
                out[k].actor != r.actor or out[k].learned().day > r.mark.day for k in r.based
            ):
                continue
            if not roots:
                roots = frozenset((r.mark.position(),))
            out[key] = Version(
                r.layer, r.actor, r.text, {"形成": r.mark}, roots, "、".join(r.based)
            )
            continue
        old = out[r.parent]
        if (
            not visible(r.sent)
            or min(r.receiver, r.sender) <= 0
            or old.actor != r.sender
            or old.learned().day > r.sent.day
        ):
            continue
        stages = {"发出": r.sent}
        road = r.channel
        earliest = r.sent.day + road.wait + road.duration.low
        if road.allowed and road.window.contains(r.sent.day) and earliest <= day:
            stages["可能抵达"] = Mark(earliest, r.sent.pin)
            for label, m in zip(
                STAGES[2:], (r.received, r.read, r.understood, r.accepted), strict=True
            ):
                if not visible(m) or m.day < earliest:
                    break
                stages[label] = m
                earliest = m.day
        out[key] = Version(
            old.layer,
            r.receiver,
            r.text or old.text,
            stages,
            roots,
            f"{r.parent}·实体{r.sender}经{road.carrier}从{road.origin}至{road.destination}",
        )
    sources = {m.pin.source.owner_id for v in out.values() for m in v.stages.values()}
    check(
        len(sources) <= 1
        and all(
            m.pin.source.domain == Domain.FINAL for v in out.values() for m in v.stages.values()
        ),
        "wrong_history",
    )
    return Trace(out)


def age(born: Interval, current: Interval, *, birthday=None, aligned=True):
    """The caller aligns calendars and experienced time. Year-only precision gives bounds."""
    if not aligned or current.high is not None and current.high < born.low:
        return None
    low = (
        max(0, current.low - born.high - int(birthday is not True)) if born.high is not None else 0
    )
    high = (
        max(0, current.high - born.low - int(birthday is False))
        if current.high is not None
        else None
    )
    return Interval(low, high)
