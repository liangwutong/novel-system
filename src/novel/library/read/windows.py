"""Physical paragraphs, chapter boundaries and explicit jumps in an approved catalog."""

from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Annotated

from pydantic import Field

from novel.core.rights import Catalog, Reader, Reading, Window
from novel.core.rights.policy import require
from novel.library.retrieve import Access


@dataclass(frozen=True, slots=True)
class Admission:
    access: Access
    queries: int
    reads: int


@dataclass(frozen=True, slots=True)
class Edition:
    catalog: Catalog = field(repr=False)
    reader: Reader = field(repr=False)
    batch: str


@dataclass(frozen=True, slots=True)
class Ref:
    request: str
    number: int
    version: str


@dataclass(frozen=True, slots=True)
class Chapter:
    volume: int | None
    chapter: int
    window: Window
    gap_before: bool


@dataclass(frozen=True, slots=True)
class Interval:
    left: Window
    right: Window
    chapters: int
    people: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Pin:
    ref: Ref
    stamp: str
    batch: str
    group: str
    hit: Window
    target: Window
    opened: tuple[Window, ...]
    intervals: tuple[Interval, ...]
    gaps: tuple[str, ...]
    receipt: str
    # Older exact-byte receipts have no process ID. They can be reopened, but
    # cannot attest that a second candidate belongs to an independent process.
    process: Annotated[int | None, Field(exclude_if=lambda value: value is None)] = None


@dataclass(frozen=True, slots=True)
class Page:
    ref: Ref
    group: str
    hit: Window
    target: Window
    opened: tuple[Window, ...]
    intervals: tuple[Interval, ...]
    gaps: tuple[str, ...]
    directory: tuple[Chapter, ...]
    reading: Reading = field(repr=False)


@dataclass(frozen=True, slots=True)
class Report:
    pages: tuple[Page, ...]
    queries: int
    expansions: int
    stopped: bool


def catalog_rows(lines, approved):
    rows = []
    for w in sorted(set(approved), key=lambda b: (b.first, b.start)):
        for n in range(w.first, w.last + 1):
            line = lines[n - 1]
            if not line.length:
                continue
            start = w.start if n == w.first else 0
            end = w.end if n == w.last else line.length
            here = Window(n, start, n, end)
            if rows and rows[-1].chapter == line.chapter and not line.gap_before:
                before = rows[-1].window
                combined = Window(before.first, before.start, n, end)
                if w.covers(combined):
                    rows[-1] = replace(rows[-1], window=combined)
                    continue
            rows.append(Chapter(line.volume, line.chapter, here, line.gap_before))
    return tuple(rows)


def normalize(catalog, allowed, windows):
    """Split missing chapters, never bridge a permit boundary or invent absent text."""
    lines = catalog.lines
    pieces = []
    for w in windows:
        require(type(w) is Window and w.last <= len(lines), "outside_package")
        a, start = w.first, w.start
        for n in range(a + 1, w.last + 2):
            if n == w.last + 1 or lines[n - 1].gap_before:
                end = w.end if n == w.last + 1 else lines[n - 2].length
                part = Window(a, start, n - 1, end)
                catalog.check_window(part)
                require(any(scope.covers(part) for scope in allowed), "unapproved_range")
                pieces.append(part)
                a, start = n, 0
    result = []
    for w in sorted(pieces, key=lambda b: (b.first, b.start, b.last, b.end)):
        if result:
            tail = result[-1]
            if tail.covers(w):
                continue
            touches = (tail.last, tail.end) >= (w.first, w.start) or (
                tail.last + 1 == w.first
                and tail.end == lines[tail.last - 1].length
                and not w.start
                and not lines[w.first - 1].gap_before
            )
            both = Window(tail.first, tail.start, w.last, w.end)
            if touches and any(scope.covers(both) for scope in allowed):
                result[-1] = both
                continue
        result.append(w)
    require(result, "empty_range")
    return tuple(result)


def first_read(candidate, kind, directory):
    steps = candidate.steps
    jumps = tuple(
        Interval(a.window, b.window, max(0, b.chapter - a.chapter - 1), b.skipped_people)
        for a, b in pairwise(steps)
        if b.skipped or b.chapter > a.chapter + 1
    )
    if kind not in ("完整过程", "跨卷过程") or not candidate.process:
        return (candidate.target,), jumps
    # Scene choices, re-entries and the closest independent actions on each line.
    opened = [candidate.hit]
    for i, step in enumerate(steps):
        opened.append(step.window)
        if len(step.people) < 2:
            continue
        prior = {
            person: next(
                (
                    p.window
                    for p in reversed(steps[:i])
                    if person in p.people and len(set(p.people) & set(step.people)) == 1
                ),
                None,
            )
            for person in step.people
        }
        independent = {w for w in prior.values() if w}
        if len(independent) >= 2:
            opened.extend(
                c.window
                for c in directory
                if abs(c.chapter - step.chapter) <= 1 and candidate.target.covers(c.window)
            )
    return tuple(opened), jumps
