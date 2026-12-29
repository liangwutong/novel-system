"""Chapter windows are structural. Prose figures are observations and planning estimates."""

from dataclasses import dataclass, replace

from novel.core.material.model import check, number


@dataclass(frozen=True)
class Interval:
    low: int = 0
    high: int | None = None

    def __post_init__(self):
        number(self.low)
        if self.high is not None:
            number(self.high, self.low)

    def contains(self, x):
        return self.low <= x and (self.high is None or x <= self.high)


@dataclass(frozen=True)
class Layout:
    ends: tuple[int, ...]
    chapters: tuple[Interval, ...]
    volumes: tuple[Interval, ...]
    book: Interval = Interval()
    target: int | None = None
    fixed: bool = True

    def __post_init__(self):
        check(
            self.ends
            and len(self.ends) == len(self.volumes)
            and self.ends[-1] == len(self.chapters),
            "bad_partition",
        )
        start = 0
        for end in self.ends:
            number(end, start + 1)
            start = end
        if self.target is not None:
            number(self.target, 1)
        check(type(self.fixed) is bool, "bad_partition")


@dataclass(frozen=True)
class Conflict:
    scope: str
    gap: int


@dataclass(frozen=True)
class Lengths:
    chapters: tuple[Interval, ...] = ()
    volumes: tuple[Interval, ...] = ()
    book: Interval | None = None
    witness: tuple[int, ...] = ()
    deviation: int | None = None
    conflict: Conflict | None = None


def apply_lengths(layout, rules):
    """Read prior, sourced scope hints without inventing chapters or changing receipts."""
    hints = {}
    for rule in rules.values():
        name = rule.anchor.removesuffix("正文")
        if name not in hints:
            hints[name] = Interval(rule.low or 0, rule.high)

    def apply(nodes, unit):
        return tuple(
            hints.get(f"第{i}{unit}", hints.get("每" + unit, item))
            for i, item in enumerate(nodes, 1)
        )

    if not hints:
        return layout
    return replace(
        layout,
        chapters=apply(layout.chapters, "章"),
        volumes=apply(layout.volumes, "卷"),
        book=hints.get("全书", layout.book),
    )


def estimate(interval):
    """Legacy numeric preferences can suggest an order of magnitude, never a veto."""
    if interval.high is None:
        return interval.low
    if not interval.low:
        return interval.high
    return (interval.low + interval.high) // 2


def lengths(layout, *, locked=(), candidate=None):
    """Keep the exact prefix; never divide a deficit or surplus among pending scenes."""
    check(layout.fixed, "joint_required")
    actual = tuple(locked) + (() if candidate is None else (candidate,))
    check(len(actual) <= len(layout.chapters), "past_book_end")
    for n in actual:
        number(n)
    target = layout.target or estimate(layout.book)
    planned = []
    volumes = []
    start = 0
    for end, volume in zip(layout.ends, layout.volumes, strict=True):
        baseline = estimate(volume)
        units = end - start
        for i in range(start, end):
            if i < len(actual):
                planned.append(actual[i])
                continue
            # Use the original phase size even if earlier chapters ran longer or shorter.
            average = baseline // units if baseline else target // len(layout.chapters)
            planned.append(estimate(layout.chapters[i]) or max(1, average))
        amount = sum(planned[start:end])
        volumes.append(Interval(amount, amount))
        start = end
    total = sum(planned)
    check(
        tuple(planned[: len(actual)]) == actual
        and len(planned) == len(layout.chapters)
        and total == sum(v.low for v in volumes),
        "bad_length_witness",
    )
    return Lengths(
        tuple(Interval(n, n) for n in planned),
        tuple(volumes),
        Interval(total, total),
        tuple(planned),
        total - target if target else None,
    )
