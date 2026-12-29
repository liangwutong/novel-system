"""Source manifests and reversible chapter parsing. Names are opaque keys, never paths."""

import codecs
import re
from dataclasses import dataclass, field

from novel.core.rights import RightsError
from novel.core.rights.policy import digest, label, positive, require


@dataclass(frozen=True, slots=True)
class Chapter:
    number: int
    key: str
    sha256: str
    title: str | None
    volume: int | None = None
    encoding: str = "utf-8"
    marks: tuple[tuple[int, str], ...] = ()

    def __post_init__(self):
        positive(self.number)
        label(self.key)
        if self.title is not None:
            label(self.title)
        digest(self.sha256)
        if self.volume is not None:
            positive(self.volume)
        require(self.encoding in ("utf-8", "gb18030"), "unsupported_encoding")
        require(type(self.marks) is tuple, "invalid_marks")
        seen = set()
        for mark in self.marks:
            require(type(mark) is tuple and len(mark) == 2, "invalid_marks")
            n, kind = mark
            positive(n)
            require(
                n not in seen and kind in ("note", "postscript", "ad", "suspect", "heading"),
                "invalid_marks",
            )
            seen.add(n)


@dataclass(frozen=True, slots=True)
class Manifest:
    work_id: str
    source_id: str
    revision: int
    group: str
    batch: str
    holder: str
    withdrawal: str
    evidence: str = field(repr=False)
    complete: bool
    total: int
    chapters: tuple[Chapter, ...]
    genres: tuple[str, ...] = ()
    author: str | None = None
    series: str | None = None
    voice: str | None = None

    def __post_init__(self):
        label(self.work_id, self.source_id, self.group, self.batch, self.holder, self.withdrawal)
        positive(self.revision)
        digest(self.evidence)
        require(self.complete is True, "unfinished_work")
        positive(self.total)
        require(type(self.genres) is tuple)
        label(*self.genres, *(i for i in (self.author, self.series, self.voice) if i is not None))
        require(type(self.chapters) is tuple and self.chapters, "empty_manifest")
        keys = set()
        for entry in self.chapters:
            require(type(entry) is Chapter and entry.number <= self.total, "invalid_chapter")
            require(
                entry.title is not None or (self.total == 1 and entry.volume is None),
                "missing_chapter_title",
            )
            require(entry.key not in keys, "duplicate_key")
            keys.add(entry.key)
            require((entry.volume is None) == (self.chapters[0].volume is None), "volume_mismatch")


@dataclass(frozen=True, slots=True)
class Location:
    key: str
    encoding: str
    start: int
    end: int
    kind: str


@dataclass(frozen=True, slots=True)
class Gap:
    first: int
    last: int
    reason: str
    before: int | None


def _conflicts(chapters):
    """Each participant of an inversion or duplicate is unsafe, including the earlier one."""
    bad = set()
    for direction in (1, -1):
        high = volume = None
        for entry in chapters[::direction]:
            n, v = direction * entry.number, direction * (entry.volume or 0)
            if high is not None and (n <= high or v < volume):
                bad.add(entry.number)
            high = n if high is None else max(high, n)
            volume = v if volume is None else max(volume, v)
    return bad


def _decode(entry, body):
    encoding = entry.encoding
    offset = 3 if encoding == "utf-8" and body.startswith(codecs.BOM_UTF8) else 0
    try:
        text = body[offset:].decode(encoding)
        require(text.encode(encoding) == body[offset:], "lossy_encoding")
    except UnicodeError:
        raise RightsError("invalid_encoding") from None
    marks = dict(entry.marks)
    rows = []
    has_body = False
    heading = content_start = 0
    for part in re.finditer(r"([^\r\n]*)(?:\r\n?|\n|$)", text):
        if part.start() == len(text):
            break
        end = offset + len(part[1].encode(encoding))
        kind = marks.pop(len(rows) + 1, "body")
        if kind == "heading":
            # A consecutive title prefix belongs to the archived file, never to the
            # body. Keep its byte contribution when locating body paragraphs.
            require(heading == len(rows) and entry.title is not None, "misplaced_heading")
            heading += 1
            content_start = part.end()
        rows.append(Location(entry.key, encoding, offset, end, kind))
        if kind == "body" and part[1].strip():
            has_body = True
        offset = end + part.end() - part.end(1)
    require(not marks, "unknown_paragraph")
    return text[content_start:], rows[heading:], has_body


def parse(doc, available):
    bad = _conflicts(doc.chapters)
    omitted = {}
    parts, locations, positions, gaps = [], [], [], []
    previous = volume = 0

    def missing(until, before):
        # Use ranges for absent chapter numbers. Never allocate by a declared book length.
        first = previous + 1
        for n in sorted(omitted):
            if first < n:
                gaps.append(Gap(first, n - 1, "missing", before))
            gaps.append(Gap(n, n, omitted[n], before))
            first = n + 1
        omitted.clear()
        if first < until:
            gaps.append(Gap(first, until - 1, "missing", before))

    for entry in doc.chapters:
        n, v = entry.number, entry.volume or 0
        if n in bad:
            omitted[n] = "order"
            continue
        if entry.key not in available:
            continue
        text, rows, has_body = _decode(entry, available[entry.key])
        if any(row.kind == "suspect" for row in rows) or not has_body:
            omitted[n] = "suspect"
            continue
        before = len(locations) + 1
        if n > previous + 1:
            missing(n, before)
        elif v > volume + 1:
            gaps.append(Gap(n, n, "volume", before))
        if parts and (
            not parts[-1].endswith(("\n", "\r"))
            or (parts[-1].endswith("\r") and text.startswith("\n"))
        ):
            parts.append("\n")
        parts.append(text)
        positions.extend((entry.volume, n, k) for k in range(1, len(rows) + 1))
        locations.extend(rows)
        previous, volume = n, v
    missing(doc.total + 1, None)
    require(positions, "no_readable_sections")
    return "".join(parts).encode(), tuple(locations), tuple(positions), tuple(gaps)
