"""Named continuous passages. No search, model calls, or ambient filesystem access."""

import hashlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from functools import cached_property
from typing import Protocol

from novel.core.material import Citation, Kind, Stored, TextVersion

from .policy import (
    Artifact,
    Grant,
    Use,
    Window,
    authorize,
    digest,
    encode,
    fingerprint,
    label,
    positive,
    require,
)


@dataclass(frozen=True, slots=True)
class Line:
    volume: int | None
    chapter: int
    ordinal: int
    length: int
    sha256: str
    gap_before: bool

    def __post_init__(self):
        if self.volume is not None:
            positive(self.volume)
        positive(self.chapter)
        positive(self.ordinal)
        positive(self.length, 0)
        digest(self.sha256)
        require(type(self.gap_before) is bool)


@dataclass(frozen=True)
class Catalog:
    work_id: str
    source_id: str
    revision: int
    original: Stored
    text: Stored
    lines: tuple[Line, ...]

    def __post_init__(self):
        label(self.work_id, self.source_id)
        positive(self.revision)
        require(
            type(self.original) is Stored
            and self.original.kind is Kind.ORIGINAL
            and type(self.text) is Stored
            and self.text.kind is Kind.TEXT
            and self.original.source == self.text.source,
            "wrong_edition",
        )
        require(type(self.lines) is tuple and bool(self.lines), "empty_package")
        previous = None
        for line in self.lines:
            require(type(line) is Line)
            if previous is not None:
                require(
                    (line.chapter, line.ordinal) > (previous.chapter, previous.ordinal), "unordered"
                )
                require((line.volume is None) == (previous.volume is None), "volume_mismatch")
                if line.volume is not None:
                    require(line.volume >= previous.volume, "unordered")
                    if line.chapter == previous.chapter:
                        require(line.volume == previous.volume, "volume_mismatch")
                    if not line.gap_before:
                        require(line.volume <= previous.volume + 1, "missing_volume")
                if not line.gap_before:
                    require(
                        (line.chapter, line.ordinal)
                        in ((previous.chapter, previous.ordinal + 1), (previous.chapter + 1, 1)),
                        "missing_paragraph",
                    )
            previous = line

    @classmethod
    def build(
        cls,
        work_id,
        source_id,
        revision,
        version: TextVersion,
        positions: tuple[tuple[int | None, int, int], ...],
        *,
        gaps: tuple[int, ...] = (),
    ):
        require(
            type(version) is TextVersion
            and type(positions) is tuple
            and len(positions) == len(version.paragraphs),
            "invalid_directory",
        )
        require(
            type(gaps) is tuple and all(type(n) is int and 1 <= n <= len(positions) for n in gaps),
            "invalid_gaps",
        )
        lines = []
        for p, where in zip(version.paragraphs, positions, strict=True):
            require(type(where) is tuple and len(where) == 3, "invalid_position")
            lines.append(Line(*where, p.end - p.start, p.sha256, p.number in gaps))
        return cls(work_id, source_id, revision, version.original, version.text, tuple(lines))

    def to_bytes(self):
        return encode({"schema": 1, "catalog": asdict(self)})

    # Only the immutable directory is memoized. Reads still revalidate files and grants.
    @cached_property
    def fingerprint(self):
        return hashlib.sha256(self.to_bytes()).hexdigest()

    def check_window(self, bounds: Window):
        require(type(bounds) is Window and bounds.last <= len(self.lines), "outside_package")
        require(
            bounds.start < self.lines[bounds.first - 1].length
            and bounds.end <= self.lines[bounds.last - 1].length,
            "outside_paragraph",
        )
        require(not any(x.gap_before for x in self.lines[bounds.first : bounds.last]), "source_gap")

    def extract(self, version: TextVersion, bounds: Window) -> Citation:
        self.check_window(bounds)
        require(
            self.original == version.original
            and self.text == version.text
            and len(self.lines) == len(version.paragraphs),
            "wrong_edition",
        )
        # Compare both immediate neighbors as well as every line in the read.
        for n in range(max(0, bounds.first - 2), min(bounds.last + 1, len(self.lines))):
            line, p = self.lines[n], version.paragraphs[n]
            require(line.sha256 == p.sha256 and line.length == p.end - p.start, "wrong_paragraph")
        return version.excerpt(bounds.first, bounds.start, bounds.last, bounds.end)


class Package(Protocol):
    def read(self, catalog: str, bounds: Window) -> Citation: ...


class Authority(Protocol):
    def require_active(self, grants: tuple[Grant, ...], *, reading: str | None = None) -> None: ...


class Cleaner(Protocol):
    # Only a final remote acknowledgement can rule out a late remote write.
    def remove(self, item: Artifact) -> bool | None: ...
    def absent(self, item: Artifact) -> bool: ...


@dataclass(frozen=True, slots=True)
class Selection:
    grant: Grant = field(repr=False)
    bounds: Window

    def __post_init__(self):
        require(type(self.grant) is Grant and type(self.bounds) is Window)


@dataclass(frozen=True, slots=True)
class Reading:
    use: Use
    selections: tuple[Selection, ...] = field(repr=False)
    citations: tuple[Citation, ...] = field(repr=False)

    @property
    def fingerprint(self):
        require(len(self.selections) == len(self.citations), "invalid_reading")
        items = []
        for selection, citation in zip(self.selections, self.citations, strict=True):
            entry = asdict(citation)
            # Citation.sha256 already commits to every UTF-8 byte.
            del entry["quote"]
            items.append([selection.grant.fingerprint, asdict(selection.bounds), entry])
        return fingerprint([1, asdict(self.use), items])


@dataclass(frozen=True, slots=True)
class Reader:
    package: Package
    authority: Authority
    subject: str
    project: str
    now: Callable[[], datetime]

    def _check(self, use, selections, reading=None):
        require(
            type(use) is Use and use.subject == self.subject and use.project == self.project,
            "wrong_subject",
        )
        require(type(selections) is tuple and bool(selections), "empty_request")
        at = self.now()
        for item in selections:
            require(type(item) is Selection)
            authorize(item.grant, use, item.bounds, at)
        self.authority.require_active(tuple(s.grant for s in selections), reading=reading)

    def prepare(self, use: Use, selections: tuple[Selection, ...]) -> Reading:
        self._check(use, selections)
        citations = tuple(self.package.read(s.grant.catalog, s.bounds) for s in selections)
        result = Reading(use, selections, citations)
        self._check(use, selections, result.fingerprint)
        return result

    def recheck(self, reading: Reading, expected: str, use: Use) -> Reading:
        """Rebuild before use or accepting a reply. An old result never grants rights."""
        require(
            type(reading) is Reading and reading.use == use and reading.fingerprint == expected,
            "reading_changed",
        )
        fresh = self.prepare(use, reading.selections)
        require(fresh == reading, "reading_changed")
        return fresh
