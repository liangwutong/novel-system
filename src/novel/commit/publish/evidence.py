"""Move exact V01/V02 occurrences to the locked text. The publisher owns the transaction."""

from dataclasses import asdict
from itertools import groupby
from operator import itemgetter

from pydantic import TypeAdapter

from novel.core.material import Domain, Source, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.verify.extract import Located
from novel.verify.extract.protocol import ChangeItem, Doubt, Pending

_ROLES = ("quote", "requirement", "mention")
_ITEMS = {
    "change": TypeAdapter(ChangeItem),
    "doubt": TypeAdapter(Doubt),
    "pending": TypeAdapter(Pending),
}


def _groups(row):
    return row.citations, row.requirements, row.mentions


def chapter_day(manifest):
    """Only a common story day may stand in for the whole chapter."""
    days = {call["moment"] for call in manifest["calls"]}
    return (days.pop() or None) if len(days) == 1 else None


def digest(rows):
    return fingerprint(
        [
            (
                n,
                kind,
                row.key,
                row.item.model_dump(),
                [[asdict(q) for q in group] for group in _groups(row)],
            )
            for n, kind, row in rows
        ]
    )


def _registered(c, version):
    src = version.text.source
    check(src.domain is Domain.FINAL and src.revision == 1, "not_final")
    key = src.owner_id, src.local_id
    saved = c.execute(
        """SELECT original_sha256,text_sha256 FROM sources
           WHERE book_id=? AND local_id=? AND domain='final' AND branch='' AND revision=1""",
        key,
    ).fetchone()
    check(
        saved and tuple(saved) == (version.original.sha256, version.text.sha256),
        "unregistered_final",
    )
    return key


def _move(row, draft, version):
    def cite(q):
        draft.verify(q)
        result = version.cite(q.spans)
        check(result.quote == q.quote, "quote_mismatch")
        return result

    moved = Located(row.key, row.item, *(tuple(map(cite, qs)) for qs in _groups(row)))
    conditions = getattr(getattr(row.item, "附项", None), "必要条件依据", ())
    for claims, quotes in ((row.item.引句, moved.citations), (conditions, moved.requirements)):
        check(
            [(v.材料别号, v.段号, v.引句) for v in claims]
            == [("本稿", q.spans[0].paragraph, q.quote) for q in quotes],
            "quote_mismatch",
        )
    return moved


def write(c, after, aggregate, version):
    """Allocate book-wide event IDs. Each group preserves its own original batch/ordinal."""
    check(c.in_transaction, "transaction_required")
    book, chapter = _registered(c, version)
    doc = aggregate.candidate
    draft = doc.version
    check(
        (book, chapter) == (after.book_id, after.last_chapter)
        and chapter == doc.chapter
        and draft.text.source
        == Source(Domain.CANDIDATE, book, doc.writer, doc.revision, doc.branch)
        and draft.text.sha256 == version.text.sha256,
        "wrong_event_source",
    )
    start = c.execute(
        "SELECT coalesce(max(event_id),0) FROM chapter_events WHERE book_id=?", (book,)
    ).fetchone()[0]
    rows = []
    for kind, items in (
        ("change", aggregate.changes),
        ("doubt", aggregate.doubts),
        ("pending", aggregate.unfinished),
    ):
        for record in items:
            rows.append((start + len(rows) + 1, kind, _move(record, draft, version)))
    c.executemany(
        """INSERT INTO chapter_events
           (book_id,event_id,chapter,memory,category,batch,item_no,payload,story_time)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            (
                book,
                n,
                chapter,
                after.memory,
                kind,
                *r.key,
                r.item.model_dump_json(),
                getattr(r.item, "时点", None),
            )
            for n, kind, r in rows
        ),
    )
    c.executemany(
        """INSERT INTO chapter_event_spans
            (book_id,event_id,chapter,role,quote_no,segment_no,paragraph_no,start_cp,end_cp,sha256)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            (book, n, chapter, role, i, j, s.paragraph, s.start, s.end, q.sha256)
            for n, _, r in rows
            for role, quotes in zip(_ROLES, _groups(r), strict=True)
            for i, q in enumerate(quotes, 1)
            for j, s in enumerate(q.spans, 1)
        ),
    )
    return tuple(rows)


def _quotes(c, key, version):
    # The span key starts with book/event. Narrow to this chapter before reading any spans.
    parts = c.execute(
        """SELECT * FROM chapter_event_spans WHERE book_id=?1 AND chapter=?2
           AND event_id IN (SELECT event_id FROM chapter_events WHERE book_id=?1 AND chapter=?2)
           ORDER BY event_id, role, quote_no, segment_no""",
        key,
    )
    found = {}
    for (n, role, i), group in groupby(parts, itemgetter("event_id", "role", "quote_no")):
        quotes = found.setdefault((n, role), [])
        rows = list(group)
        spans = tuple(Span(r["paragraph_no"], r["start_cp"], r["end_cp"]) for r in rows)
        q = version.cite(spans)
        check(
            i == len(quotes) + 1
            and all(
                r["segment_no"] == j and r["sha256"] == q.sha256 for j, r in enumerate(rows, 1)
            ),
            "changed_event_quote",
        )
        quotes.append(q)
    return found


def read(c, version):
    """Read the whole locked set, verify its seal, then allow consumers to filter it."""
    key = _registered(c, version)
    lock = c.execute(
        """SELECT l.event_count, l.events_digest, s.memory FROM chapter_locks l
           JOIN book_snapshots s USING(book_id,snapshot_id)
           WHERE l.book_id=? AND l.chapter=s.last_chapter AND l.chapter=?""",
        key,
    ).fetchone()
    check(lock, "missing_lock")
    found = _quotes(c, key, version)
    rows = []
    for event in c.execute(
        "SELECT * FROM chapter_events WHERE book_id=? AND chapter=? ORDER BY event_id", key
    ):
        n, kind = event["event_id"], event["category"]
        value = _ITEMS[kind].validate_json(event["payload"])
        check(
            event["memory"] == lock["memory"]
            and event["story_time"] == getattr(value, "时点", None),
            "changed_event",
        )
        groups = (tuple(found.pop((n, role), ())) for role in _ROLES)
        rows.append((n, kind, Located((event["batch"], event["item_no"]), value, *groups)))
    check(
        not found and len(rows) == lock["event_count"] and digest(rows) == lock["events_digest"],
        "changed_event",
    )
    return tuple(rows)
