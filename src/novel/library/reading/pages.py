"""Choose the next responsibility, then let T02 measure the actual request."""

import re
from dataclasses import dataclass, field

from novel.core.rights import Catalog, Grant, Reading, Window
from novel.core.rights.policy import require
from novel.library.evidence.checks import excerpts
from novel.library.selection import Part


@dataclass(frozen=True, slots=True)
class Source:
    part: Part
    catalog: Catalog
    allowed: tuple[Window, ...]
    grant: Grant
    original: Reading = field(repr=False)
    gaps: tuple[str, ...]


def _cut(text, limit, count):
    lo, hi = 0, len(text)
    while lo < hi:
        n = (lo + hi + 1) // 2
        if count(text[:n]) <= limit:
            lo = n
        else:
            hi = n - 1
    require(lo > 0, "reading_window_too_small")
    hits = list(re.finditer(r"[。！？!?…][」』”’）]*", text[:lo]))
    return hits[-1].end() if hits else lo


def page(text, cursor, limit, count):
    """Prefer whole paragraphs. Limit is the net new text only; T02 checks all overhead."""
    first, left = cursor
    stop = None
    for n in range(first, max(text) + 1):
        start, line = text[n]
        offset = left if n == first else start
        segment = line[offset - start :]
        if not segment:
            continue
        tokens = count(segment)
        if tokens > limit:
            if stop:
                break
            end = left + _cut(segment, limit, count)
            return Window(first, left, n, end)
        stop = (n, start + len(line))
        limit -= tokens
    require(stop, "empty_reading_batch")
    return Window(first, left, *stop)


def following(text, body):
    origin, line = text[body.last]
    if body.end < origin + len(line):
        return body.last, body.end
    return next(((n, text[n][0]) for n in range(body.last + 1, max(text) + 1) if text[n][1]), None)


def opened(text, body):
    last = body.last
    start = body.start if body.first == last else text[last][0]
    return Window(last, start, last, body.end)


def sections(source):
    for i, citation in enumerate(source.original.citations):
        windows = source.part.windows
        current = windows[i]
        later = windows[i + 1] if i + 1 < len(windows) else None
        yield current, excerpts(citation), (later.first, later.start) if later else None
