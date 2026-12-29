"""Select bounded repair spans from discontinuities, never infer an outcome."""

from novel.core.material import Span
from novel.core.material.model import check
from novel.verify.extract.materials import remaining


def position(row):
    end = row.source.spans[-1]
    return end.paragraph, end.end, row.key


def targets(base, groups, recheck):
    pages = base.candidate.version.paragraphs
    if recheck == "all":
        return tuple(p.number for p in pages)
    chosen = set()
    if recheck is not None:
        check(isinstance(recheck, tuple) and recheck, "invalid_recheck")
        for s in recheck:
            check(type(s) is Span and s.paragraph <= len(pages), "invalid_recheck")
            p = pages[s.paragraph - 1]
            check(s.end <= p.end - p.start, "invalid_recheck")
            chosen.add(s.paragraph)
    for row in base.doubts:
        chosen.update(s.paragraph for q in row.citations for s in q.spans)
    for r in base.unfinished:
        start = position(r)[0]
        g = next(g for g in groups if g.first <= start <= g.last)
        if g.last < len(pages):
            chosen.update(range(start, g.last + 2))

    # Keep the two halves of a handoff together when their local readings differed.
    sent = {}
    for row in sorted(base.changes, key=position):
        e = row.item
        if e.种类 != "物件":
            continue
        n = position(row)[0]
        a = e.附项
        key = e.对象, a.事项
        if e.后态 == "已交出":
            if key in sent:
                chosen.update((sent[key], n))
            sent[key] = n
        elif e.后态 in ("已接收", "已转让") and key in sent:
            start = sent.pop(key)
            if any(start <= g.last < n for g in groups):
                chosen.update(range(start, n + 1))
    for n in sent.values():
        if n < len(pages):
            chosen.update((n, n + 1))
    return tuple(sorted(chosen))


def next_spans(draft, groups, chosen, covered):
    """Freeze complete paragraphs first. A split may only shorten the last responsibility."""
    rest = remaining(draft, covered, selected=chosen)
    if not rest:
        return ()
    stop = group(groups, rest[0].paragraph).last
    for k, span in enumerate(rest):
        if span.paragraph > stop or span.paragraph != rest[0].paragraph + k:
            return rest[:k]
    return rest


def group(groups, n):
    return next(g for g in groups if g.first <= n <= g.last)


def connected(groups, before, after):
    a, b = group(groups, before), group(groups, after)
    return before <= after <= before + 1 and (a.moment == b.moment or 0 < a.moment < b.moment)


def continues(pending, prior, following):
    """A blank or unrelated batch does not resolve an open action."""
    old = pending.item
    if any(r.item.事项 == old.事项 and r.item.在场者 == old.在场者 for r in following.unfinished):
        return True
    for row in following.changes:
        if pending.source in row.citations[:-1]:
            return True
        end = row.item
        if end.种类 != "物件" or end.后态 != "已接收":
            continue
        for event in prior.changes:
            start = event.item
            if (
                event.source == pending.source
                and start.种类 == "物件"
                and start.后态 == "已交出"
                and start.对象 == end.对象
                and start.附项.事项 == end.附项.事项
                and start.附项.交出方 == end.附项.交出方
                and start.附项.接收方 == end.附项.接收方
            ):
                return True
    return False
