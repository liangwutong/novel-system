"""Independent raw windows and C03-backed descriptions, with one source scope."""

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import batched

from novel.core.rights import Window
from novel.core.rights.policy import require
from novel.library.evidence.checks import checksum, excerpts

from .text import _anonymous, event_text


@dataclass(frozen=True, slots=True)
class Document:
    kind: str
    number: int
    bounds: Window
    text: str = field(repr=False)
    scenes: tuple[tuple[int, Window], ...]


def _window(record):
    first = min((q.paragraph, q.start) for q in record.quotes)
    last = max((q.paragraph, q.end) for q in record.quotes)
    return Window(*first, *last)


def documents(reading, prepared, records):
    """Missing optional annotations never remove a searchable paragraph."""
    scenes = {r.number: _window(r) for r in records if r.kind == "scene"}
    locations = defaultdict(list)
    for number, w in scenes.items():
        for p in range(w.first, w.last + 1):
            locations[p].append((number, w))
    for p, (start, line) in excerpts(reading.citations[0]).items():
        if prepared.locations[p - 1].kind == "body" and line.strip():
            yield Document(
                "original", p, Window(p, start, p, start + len(line)), line, tuple(locations[p])
            )

    mentions = defaultdict(dict)
    for row in records:
        if row.kind == "name":
            mentions[row.data.scene][row.number] = row.data
    for row in records:
        d = row.data
        if row.kind == "event":
            scene = d.scene
            names = mentions[scene]
            if (
                scene not in scenes
                or d.actor not in names
                or (d.target_name and d.target_name not in names)
            ):
                continue
            text = event_text(d, names)
        elif row.kind == "scene":
            scene = row.number
            names = mentions[scene]
            context = "。".join(q.text for q in row.quotes)
            text = _anonymous(
                "。".join(filter(None, (d.occasion, d.speech, d.response, context))), names
            )
        elif row.kind == "description":
            scene = d.object_id if d.target == "scene" else None
            text = d.search
        else:
            continue
        anchor = _window(row)
        yield Document(row.kind, row.number, anchor, text, ((scene, anchor),) if scene else ())


def attendance(records):
    scenes = {r.number: _window(r) for r in records if r.kind == "scene"}
    seen = set()
    for record in records:
        if record.kind == "name" and record.data.scene in scenes:
            key = record.data.person, record.data.scene
            if key not in seen:
                seen.add(key)
                yield (*key, scenes[key[1]])


def parts(encoder, lexicon, documents, lines):
    for group in batched(documents, 32):
        splits = encoder.split(tuple(d.text for d in group))
        for doc, slices in zip(group, splits, strict=True):
            cursor = 0
            for part, (start, end, count) in enumerate(slices, 1):
                require(
                    cursor == start < end <= len(doc.text) and 0 < count <= 8192, "invalid_split"
                )
                cursor = end
                piece = doc.text[start:end]
                if not piece.strip():
                    continue
                w = doc.bounds
                if doc.kind == "original":
                    w = Window(w.first, w.start + start, w.last, w.start + end)
                yield (
                    (
                        doc.kind,
                        doc.number,
                        part,
                        lines[w.first - 1].chapter,
                        w.first,
                        w.start,
                        w.last,
                        w.end,
                        [
                            n
                            for n, area in doc.scenes
                            if (area.first, area.start) < (w.last, w.end)
                            and (area.last, area.end) > (w.first, w.start)
                        ],
                        count,
                        checksum(piece),
                        " ".join(lexicon.tokens(piece)),
                    ),
                    piece,
                )
            require(cursor == len(doc.text), "incomplete_split")
