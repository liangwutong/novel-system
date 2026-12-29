"""A review reads approved commission passages and published chapters, never candidates."""

import json
from dataclasses import asdict

from novel.core.material import Domain, Source, Span
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.memory.replay import frames
from novel.memory.replay.projection import project
from novel.storage.sqlite import sources
from novel.workflow import graph

from .model import Case, Doubt


def evidence_id(case):
    # An unrelated plan or snapshot change is not new evidence.
    d = case.doubt
    return fingerprint(
        [d.reason, d.question, d.events, d.resolves, [asdict(q) for q in case.quotes]]
    )


def new_materials(c, book, d, quotes):
    if not d.resolves:
        return ()
    row = c.execute(
        "SELECT query FROM memory_reviews WHERE book_id=? AND revision=?", (book, d.resolves)
    ).fetchone()
    check(row, "wrong_dispute")
    prior = json.loads(row[0])
    old = [(ch or -1, lo, hi) for ch, lo, hi in prior["ranges"]]
    old.extend((-doc, lo, hi) for doc, lo, hi in prior.get("commission", ()))
    fresh = []
    for i, q in enumerate(quotes, 1):
        ch = q.source.local_id if q.source.domain == Domain.FINAL else -q.source.local_id
        p = q.spans[0].paragraph
        if not any(ch == k and lo <= p <= hi for k, lo, hi in old):
            fresh.append(f"M{i}")
    check(fresh, "no_new_evidence")
    return tuple(fresh)


def prepare(c, store, snapshot, doubt: Doubt):
    b = snapshot.book_id
    check(
        snapshot.last_chapter
        and graph.head(c, b) == snapshot
        and not c.execute("SELECT 1 FROM delivery_freezes WHERE book_id=?", (b,)).fetchone(),
        "stale_correction",
    )
    d = doubt
    check(
        d.reason in ("漏记", "误认", "补叙", "变化", "冲突")
        and d.question.strip()
        and d.ranges
        and len(set(d.events)) == len(d.events)
        and len(set(d.affected)) == len(d.affected)
        and all(x.strip() for x in d.affected),
        "wrong_correction_scope",
    )
    number(d.resolves)
    pages = frames(c, store, snapshot)
    state = project(c, snapshot, pages)
    available = {
        e.event: e for e in (*state.events, *state.unresolved) if hasattr(e.row.item, "种类")
    }
    if d.resolves:
        pair = state.disputes.get(d.resolves)
        check(pair and tuple(e.event for e in pair) == d.events, "wrong_dispute")
        available = {e.event: e for e in pair}
    for n in d.events:
        number(n, 1)
        check(n in available, "missing_correction_event")
    events = tuple(available[n] for n in d.events)
    materials = {}
    ranges = []
    for ch, lo, hi in d.ranges:
        number(ch)
        ranges.append((ch or -1, lo, hi))
    for doc, lo, hi in d.commission:
        number(doc, 1)
        ranges.append((-doc, lo, hi))
    for ch, start, stop in ranges:
        number(start, 1)
        number(stop, start)
        check(ch <= len(pages), "unlocked_correction")
        if ch > 0:
            v = pages[ch - 1].version
        else:
            v = sources.load(c, store, Source(Domain.COMMISSION, b, -ch, snapshot.commission))
        check(stop <= len(v.paragraphs), "wrong_correction_range")
        for p in v.paragraphs[start - 1 : stop]:
            if p.end > p.start:
                q = v.cite((Span(p.number, 0, p.end - p.start),))
                if q.quote.strip():
                    materials[ch, p.number] = q
    check(materials and any(ch > 0 for ch, _ in materials), "missing_locked_source")
    for e in events:
        check(
            all((e.chapter, s.paragraph) in materials for q in e.row.citations for s in q.spans),
            "missing_correction_event",
        )
    if d.source:
        from novel.verify.semantic import pending

        advice = next((f for f in pending(c, store, snapshot) if f.key == d.source), None)
        check(
            advice
            and advice.concern.question == d.question
            and (
                advice.concern.index in d.events
                or not d.events
                and advice.concern.index not in available
            )
            and all(
                (q.source.local_id, s.paragraph) in materials
                for q in advice.quotes
                for s in q.spans
            ),
            "missing_correction_referral",
        )
    if d.reason in ("变化", "冲突") or d.resolves or len(events) == 2:
        check(len(events) == 2, "missing_correction_pair")
        a, z = sorted(e.position[:2] for e in events)
        check(
            all(
                (n, p.number) in materials
                for n in range(a[0], z[0] + 1)
                for p in pages[n - 1].version.paragraphs
                if a <= (n, p.number) <= z and p.end > p.start
            ),
            "unread_interval",
        )
    quotes = tuple(materials.values())
    return Case(
        snapshot,
        d,
        events,
        quotes,
        pages,
        new_materials(c, b, d, quotes),
        tuple(available.values()),
    )


def referrals(c, store, snapshot):
    """Route unresolved V06 observations. A completed V03, even inconclusive, cannot resubmit itself."""
    from novel.verify.semantic import pending

    advice = pending(c, store, snapshot)
    if not advice:
        return ()
    b = snapshot.book_id
    done = {
        json.loads(r[0])["source"]
        for r in c.execute(
            "SELECT query FROM memory_reviews WHERE book_id=? AND effect IS NOT NULL", (b,)
        )
    }
    state = project(c, snapshot, frames(c, store, snapshot))
    changes = {
        e.event: e for e in (*state.events, *state.unresolved) if hasattr(e.row.item, "种类")
    }
    doubts = []
    for a in advice:
        if a.key in done:
            continue
        event = changes.get(a.concern.index)
        quotes = (*(event.row.citations if event else ()), *a.quotes)
        coordinates = tuple(
            dict.fromkeys(
                (q.source.local_id, s.paragraph, s.paragraph) for q in quotes for s in q.spans
            )
        )
        doubts.append(
            Doubt(
                "误认" if event else "漏记",
                a.concern.question,
                (event.event,) if event else (),
                coordinates,
                source=a.key,
            )
        )
    return tuple(doubts)
