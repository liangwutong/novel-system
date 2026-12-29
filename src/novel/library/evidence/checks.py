"""Resolve exact phrases, then validate the local graph before publishing any row."""

from collections import defaultdict
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256

from novel.core.rights import RightsError, Window
from novel.core.rights.policy import positive, require

from .records import (
    KINDS,
    Awareness,
    Description,
    Disclosure,
    Link,
    Member,
    Name,
    Quote,
    Record,
    Relation,
    Scene,
    dependencies,
)


def excerpts(citation):
    parts = {}
    pos = 0
    for span in citation.spans:
        end = pos + span.end - span.start
        parts[span.paragraph] = (span.start, citation.quote[pos:end])
        pos = end + (2 if citation.quote.startswith("\r\n", end) else 1)
    return parts


def checksum(text):
    return sha256(text.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Entry:
    data: object
    verified: bool
    anchors: tuple[tuple[int, int, int, str], ...]

    @property
    def first(self):
        return self.anchors[0][:2]

    @property
    def last(self):
        p, _, end, _ = self.anchors[-1]
        return p, end


def _locate(q, version, parts, catalog):
    require(type(q) is Quote and q.version == version, "wrong_edition")
    positive(q.paragraph)
    require(q.paragraph in parts and type(q.text) is str and q.text.strip(), "invalid_quote")
    offset, line = parts[q.paragraph]
    require(
        offset == 0 and len(line) == catalog.lines[q.paragraph - 1].length, "full_line_required"
    )
    start = line.find(q.text)
    require(start >= 0 and line.find(q.text, start + 1) < 0, "ambiguous_or_missing")
    return q.paragraph, start, start + len(q.text), checksum(q.text)


def _cover(entries, area, catalog):
    """All non-empty code points in the responsibility window occur once, in order."""
    expected = (area.first, area.start)
    for item in sorted(entries, key=lambda row: row.first):
        for p, start, end, _ in item.anchors:
            require((p, start) == expected, "scene_gap_or_overlap")
            while p < area.last and end == catalog.lines[p - 1].length:
                p, end = p + 1, 0
            expected = (p, end)
    require(expected == (area.last, area.end), "incomplete_scene")


def locate(records, selection, parts, catalog, responsibility, prepared):
    require(type(records) is tuple and records, "empty_batch")
    version = selection.grant.catalog
    found = {}
    scenes = []
    for record in records:
        require(type(record) is Record and type(record.verified) is bool, "invalid_record")
        positive(record.number)
        kind = type(record.data).__name__.lower()
        key = kind, record.number
        require(KINDS.get(kind) is type(record.data) and key not in found, "invalid_record")
        data = KINDS[kind].model_validate(record.data)
        require(type(record.quotes) is tuple and record.quotes, "empty_evidence")
        marks = tuple(_locate(q, version, parts, catalog) for q in record.quotes)
        for a, b in zip(marks, marks[1:], strict=False):
            require((a[0], a[2]) <= b[:2], "evidence_order")
        require(all(prepared.locations[m[0] - 1].kind == "body" for m in marks), "non_body")
        row = found[key] = Entry(data, record.verified, marks)
        if isinstance(data, Scene):
            scenes.append(row)
            if data.readable is not None:
                require(
                    selection.bounds.covers(data.readable)
                    and data.readable.covers(Window(*row.first, *row.last)),
                    "invalid_neighbors",
                )
            for phrase in (data.speech, data.response):
                if phrase:
                    require(any(phrase in q.text for q in record.quotes), "invalid_speech")
        if isinstance(data, Name):
            require(any(data.original in q.text for q in record.quotes), "wrong_name")
        if isinstance(data, Description):
            if data.target == "volume":
                require(
                    all(catalog.lines[m[0] - 1].volume == data.object_id for m in marks),
                    "wrong_volume",
                )
            elif data.target == "work":
                require(data.object_id == 1, "wrong_work")
    require(bool(scenes) == (responsibility is not None), "responsibility_required")
    if scenes:
        require(
            type(responsibility) is Window and selection.bounds.covers(responsibility),
            "invalid_responsibility",
        )
        _cover(scenes, responsibility, catalog)
    return found


def validate(existing, added):
    all_rows = existing | added
    for key, row in added.items():
        require(key not in existing or existing[key] == row, "record_conflict")
        data = row.data
        refs = {}
        for role, target, n in dependencies(key[1], data):
            parent = all_rows.get((target, n))
            require(parent is not None, "unknown_reference")
            require(parent.verified or not row.verified, "unverified_reference")
            refs[role] = parent
            if role == "scene":
                require(parent.first <= row.first and row.last <= parent.last, "outside_scene")
            elif role in {"actor", "target_name"}:
                require(
                    parent.data.scene == data.scene and parent.first <= row.last,
                    "wrong_participant",
                )
            elif role in {"person", "sender", "recipient"}:
                require(parent.data.person == n and parent.first <= row.last, "unknown_person")
            elif role == "event":
                require(
                    parent.data.scene == data.scene and parent.first <= row.last,
                    "wrong_event_scene",
                )
            elif role == "previous":
                require(parent.last < row.last, "future_interpretation")
            elif role == "object":
                require(parent.last <= row.last, "undisclosed_reference")
            else:
                require(parent.first <= row.last, "undisclosed_reference")
        if isinstance(data, (Disclosure, Awareness)):
            require(
                refs["member"].first <= row.first and row.last <= refs["member"].last,
                "acquisition_outside_member",
            )
        if isinstance(data, Relation):
            require(data.sender != data.recipient, "same_person")
        if isinstance(data, Disclosure) and data.previous:
            old = refs["previous"].data.member
            require(
                all_rows["member", old].data.process == refs["member"].data.process,
                "wrong_interpretation",
            )
    scenes = []
    stories = defaultdict(list)
    links = set()
    graph = TopologicalSorter()
    for row in all_rows.values():
        data = row.data
        if isinstance(data, Scene):
            scenes.append((row.first, row.last))
        elif isinstance(data, Member):
            stories[data.process].append((data.position, row.first, row.last, data.skipped))
        elif isinstance(data, Link):
            key = data.left, data.right, data.relation, row.anchors
            require(data.left != data.right and key not in links, "invalid_link")
            links.add(key)
            if row.verified and data.relation in ("before", "cause"):
                graph.add(data.right, data.left)
    scenes.sort()
    require(all(a[1] <= b[0] for a, b in zip(scenes, scenes[1:], strict=False)), "scene_overlap")
    for sequence in stories.values():
        previous = None
        for i, (position, start, end, skip) in enumerate(sorted(sequence, key=lambda x: x[0]), 1):
            require(position == i and (previous is None or previous <= start), "narrative_order")
            if skip:
                require(
                    previous is not None
                    and previous <= (skip.first, skip.start)
                    and (skip.last, skip.end) <= start,
                    "invalid_skip",
                )
            previous = end
    try:
        graph.prepare()
    except CycleError:
        raise RightsError("time_cycle") from None
