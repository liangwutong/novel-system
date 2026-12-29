"""Paragraph ownership is local. Adjacent text is never another model's responsibility."""

import re
from dataclasses import dataclass
from hashlib import sha256

from novel.core.rights import Window
from novel.core.rights.policy import positive, require


@dataclass(frozen=True, slots=True)
class Batch:
    number: int
    chapter: int
    group: int
    responsibility: Window
    readable: Window
    slices: tuple[Window, ...]


def source(reading, prepared):
    lines, ends = {}, {}
    for citation in reading.citations:
        cursor = 0
        for span in citation.spans:
            n = span.paragraph
            meta = prepared.edition.catalog.lines[n - 1]
            end = cursor + span.end - span.start
            text = citation.quote[cursor:end]
            require(
                prepared.includes(n)
                and n not in lines
                and len(text) == meta.length
                and sha256(text.encode()).hexdigest() == meta.sha256,
                "wrong_paragraph",
            )
            lines[n] = text
            ends[n] = (
                citation.quote[end : end + 2]
                if citation.quote.startswith("\r\n", end)
                else citation.quote[end : end + 1]
            )
            cursor = end + len(ends[n])
    require(
        all(
            i in lines or not m.length or not prepared.includes(i)
            for i, m in enumerate(prepared.edition.catalog.lines, 1)
        ),
        "missing_paragraph",
    )
    return lines, ends


def _pieces(n, line, limit):
    start = 0
    while start < len(line):
        stop = min(len(line), start + limit)
        if stop < len(line):
            for hit in re.finditer(r"[。！？!?…][」』”’）]*", line[start:stop]):
                stop = start + hit.end()
        yield Window(n, start, n, stop)
        start = stop


def _range(first, last):
    return Window(first.first, first.start, last.last, last.end)


def partition(prepared, lines, *, limit, neighbor):
    positive(limit)
    positive(neighbor, 0)
    batches = []
    key = (0, 0)
    group = 0
    active = False
    owned = []
    length = 0
    for n, (meta, loc) in enumerate(
        zip(prepared.edition.catalog.lines, prepared.locations, strict=True), 1
    ):
        if meta.gap_before or loc.kind != "body":
            active = False
        if loc.kind != "body" or not lines.get(n):
            continue
        if not active:
            group += 1
            active = True
        for piece in _pieces(n, lines[n], limit):
            size = piece.end - piece.start
            if owned and (length + size > limit or (group, meta.chapter) != key):
                batches.append((*key, tuple(owned)))
                owned = []
                length = 0
            key = group, meta.chapter
            owned.append(piece)
            length += size
    require(owned, "no_body")
    batches.append((*key, tuple(owned)))
    for i, (group, chapter, pieces) in enumerate(batches):
        owned = _range(pieces[0], pieces[-1])
        left = right = owned
        if neighbor and i and batches[i - 1][0] == group:
            p = batches[i - 1][2][-1]
            left = Window(p.first, max(p.start, p.end - neighbor), p.last, p.end)
        if neighbor and i + 1 < len(batches) and batches[i + 1][0] == group:
            p = batches[i + 1][2][0]
            right = Window(p.first, p.start, p.last, min(p.end, p.start + neighbor))
        yield Batch(i + 1, chapter, group, owned, _range(left, right), pieces)


def chapters(prepared, lines, ends, groups):
    """Recompose each body from the staged scene quotes, preserving internal CR/LF."""
    from novel.library.evidence import Scene

    pieces = {}
    previous = 0
    for group in groups:
        for record in group.records:
            if not isinstance(record.data, Scene):
                continue
            for q in record.quotes:
                require(q.paragraph >= previous, "reordered_scene")
                previous = q.paragraph
                pieces.setdefault(q.paragraph, []).append(q.text)
    hashes = {}
    catalog = prepared.edition.catalog
    for n, (meta, loc) in enumerate(zip(catalog.lines, prepared.locations, strict=True), 1):
        if loc.kind != "body" or not prepared.includes(n):
            continue
        text = "".join(pieces.pop(n, ()))
        require(
            text == lines.get(n, "") and sha256(text.encode()).hexdigest() == meta.sha256,
            "chapter_mismatch",
        )
        h = hashes.setdefault(meta.chapter, sha256())
        h.update(text.encode())
        if (
            n < len(catalog.lines)
            and catalog.lines[n].chapter == meta.chapter
            and prepared.locations[n].kind == "body"
        ):
            h.update(ends.get(n, "").encode())
    require(not pieces, "extra_paragraph")
    return tuple((chapter, h.hexdigest()) for chapter, h in hashes.items())
