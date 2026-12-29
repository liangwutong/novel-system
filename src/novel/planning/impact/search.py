"""N09. Privileged re-reading of a bounded, locked prefix. No inference from a search miss."""

import re
from collections import defaultdict
from dataclasses import dataclass

from novel.core.material import Citation, Domain, Versions
from novel.core.material.model import check, number
from novel.memory.correction import Doubt
from novel.memory.replay.projection import project
from novel.workflow import graph

from .match import _amount, _role


@dataclass(frozen=True, repr=False)
class Batch:
    chapter: int
    first: int
    last: int
    edges: tuple[Citation, ...]
    hits: tuple[Citation, ...]
    ambiguous: bool


@dataclass(frozen=True, repr=False)
class Report:
    snapshot: Versions
    receipt: str
    first: int
    last: int
    index_through: int
    complete: bool
    batches: tuple[Batch, ...]
    status: str
    events: tuple[int, ...] = ()
    doubt: Doubt | None = None

    @property
    def hits(self):
        return tuple(q for row in self.batches for q in row.hits)


def ranges(chain, first, last):
    """Full-chapter scope for the private impact task only."""
    number(first, 1)
    number(last, first)
    return tuple((f.chapter, 1, len(f.version.paragraphs)) for f in chain.frames[first - 1 : last])


def _union(chain, allowed, first, last):
    merged = []
    for chapter, a, z in sorted(allowed):
        number(chapter, 1)
        number(a, 1)
        number(z, a)
        check(
            chapter <= len(chain.frames) and z <= len(chain.frames[chapter - 1].version.paragraphs),
            "outside_impact_scope",
        )
        if first <= chapter <= last:
            if merged and merged[-1][0] == chapter and a <= merged[-1][2] + 1:
                _, a0, z0 = merged.pop()
                a, z = a0, max(z, z0)
            merged.append((chapter, a, z))
    return tuple(merged)


def _literal(text, first, last):
    # Deliberately narrow. A paraphrasable event or an optional phrase is not decidable by search.
    match = re.fullmatch(
        r"第([1-9][0-9]{0,17})(?:章?至第?([1-9][0-9]{0,17}))?章正文(?:必须|须)(?:逐字|原样)(?:出现|写出|写明)“([^“”\n]+)”[。]?",
        text.strip(),
    )
    if match and (int(match[1]), int(match[2] or match[1])) == (first, last):
        return match[3].strip()


def _required(c, s, requirement, first, last):
    if requirement is None:
        return None
    src = requirement.source
    check(
        src.domain == Domain.COMMISSION
        and src.owner_id == s.book_id
        and src.revision == s.commission
        and len(requirement.spans) == 1,
        "wrong_impact_requirement",
    )
    span = requirement.spans[0]
    # A cut-down quotation could omit an exception or an alternative in the same paragraph.
    row = c.execute(
        """SELECT r.kind,r.state,r.replaced_by,p.end_cp-p.start_cp amount
        FROM memory_evidence e JOIN memory_publications m USING(book_id,revision,commission)
        JOIN memory_records r ON r.book_id=e.book_id AND r.revision=e.revision AND r.id=e.record_id
        JOIN sources s ON s.book_id=e.book_id AND s.domain='commission' AND s.local_id=e.material AND s.revision=e.commission
        JOIN source_paragraphs p USING(book_id,domain,local_id,branch)
        WHERE e.book_id=? AND e.material=? AND e.commission=? AND e.paragraph=? AND e.start_cp=? AND e.end_cp=?
        AND e.sha256=? AND s.text_sha256=? AND s.original_sha256=? AND p.revision=e.commission
        AND p.paragraph_no=e.paragraph AND m.revision<=? ORDER BY r.kind='要求' DESC LIMIT 1""",
        (
            s.book_id,
            src.local_id,
            src.revision,
            span.paragraph,
            span.start,
            span.end,
            requirement.sha256,
            requirement.text_sha256,
            requirement.original_sha256,
            s.memory,
        ),
    ).fetchone()
    check(row, "unconfirmed_impact_requirement")
    if tuple(row) == ("要求", "待办", None, span.end) and span.start == 0:
        return _literal(requirement.quote, first, last)


def _contains(version, phrase):
    """Treat an apparent match over a physical wrap as unresolved rather than absent."""
    text = "".join(
        version.excerpt(p.number, 0, p.number, p.end - p.start).quote
        for p in version.paragraphs
        if p.end > p.start
    )
    return phrase in text or "".join(phrase.split()) in "".join(text.split())


def _progress(c, s, chain, receipt):
    b = s.book_id
    check(
        graph.head(c, b) == s
        and len(chain.frames) == s.last_chapter
        and chain.day is None
        and chain.last.snapshot.book_id == b
        and chain.last.snapshot.commission == s.commission
        and chain.receipt == receipt,
        "wrong_impact_version",
    )
    end = c.execute(
        "SELECT receipt_id FROM chapters WHERE book_id=? AND chapter_no=?", (b, s.last_chapter)
    ).fetchone()
    check(end and str(end[0]) == receipt, "wrong_impact_receipt")
    row = c.execute(
        """SELECT last_chapter FROM index_watermarks JOIN book_snapshots USING(book_id,snapshot_id)
       WHERE book_id=? AND index_name='fts' AND commission=? AND memory<=? AND last_chapter<=?""",
        (b, s.commission, s.memory, s.last_chapter),
    ).fetchone()
    return row[0] if row else 0


def _aliases(chain, events, people):
    by_name = defaultdict(set)
    for r in chain._initial:
        if r.subject and r.state == "已核" and r.name:
            by_name[r.name].add(r.subject)
    for e in events:
        for p in e.parties:
            if p.entity:
                by_name[p.name].add(p.entity)
                if (
                    e.row.item.种类 == "称谓"
                    and p.role == "所指"
                    and e.row.item.附项.新称 in e.row.source.quote
                ):
                    by_name[e.row.item.附项.新称].add(p.entity)
    return {
        w: ids
        for w, ids in by_name.items()
        if ids.intersection(people) and w not in ("待证", "无", "未说明")
    }


def _variants(terms, names):
    """An alias is a recall hint only. Never use a substituted name as a verified occurrence."""
    variants = []
    for term in terms:
        values = {term}
        for name, ids in names.items():
            if name in term and len(ids) == 1:
                values.update(
                    term.replace(name, alias) for alias, other in names.items() if other == ids
                )
        variants.append(tuple(sorted(values)))
    return variants


def _locate(version, q, variants):
    found = []
    for words in variants:
        matches = [
            hit
            for word in words
            if word in q.quote
            for hit in version.locate(q.spans[0].paragraph, word, within=q).candidates
        ]
        if not matches:
            return ()
        found.extend(matches)
    return tuple(dict.fromkeys(found))


def _matches(event, quote, people, terms):
    if not people <= {p.entity for p in event.parties}:
        return False
    item = event.row.item
    if not any(
        q.source == quote.source
        and any(
            s.paragraph == quote.spans[0].paragraph
            and s.start <= quote.spans[0].start
            and s.end >= quote.spans[0].end
            for s in q.spans
        )
        for q in event.row.citations
    ):
        return False
    if item.种类 == "物件":
        return item.后态 == "已接收" and re.search("接过|接收|收下|收到", quote.quote)
    return all(
        term in (item.后态, getattr(item.附项, "动作", None), getattr(item.附项, "结果", None))
        for term in terms
    )


def _receipt(e, people, terms, assets):
    # Reuse the same receipt syntax as the condition check. Only the actual quote is returned.
    item = e.row.item
    if len(terms) != 1 or item.种类 != "物件" or item.后态 != "已接收" or item.附项.事项 != "持有":
        return False
    ids = tuple(_role(e, k) for k in ("对象", "交出方", "接收方"))
    asset = assets.get(f"实体{ids[0]}")
    return all(ids) and people <= set(ids) and asset and _amount(terms[0], item, asset.unit)


def scan(
    c,
    snapshot,
    chain,
    receipt,
    *,
    first,
    last,
    people=(),
    terms=(),
    requirement=None,
    allowed=(),
    batch=32,
):
    """Reopen the signed frames. A hit is a candidate for a separate condition check."""
    number(batch, 1)
    expected = ranges(chain, first, last)
    index = _progress(c, snapshot, chain, receipt)
    scope = _union(chain, allowed, first, last)
    complete = scope == expected and last <= snapshot.last_chapter
    literal = _required(c, snapshot, requirement, first, last)
    terms = tuple(dict.fromkeys(terms or ((literal,) if literal else ())))
    check(
        all(type(t) is str and t.strip() and "\n" not in t and "\r" not in t for t in terms),
        "missing_impact_term",
    )
    people = set(people)
    for n in people:
        number(n, 1)
    # The chapter lock and current correction are distinct receipts.
    view = (
        chain.projection
        if chain.last.memory == snapshot.memory
        else project(c, snapshot, chain.frames)
    )
    visible = defaultdict(list)
    excluded = {e.event for e in view.unresolved}
    excluded.update(e.event for pair in view.disputes.values() for e in pair)
    active = (
        [e for e in view.events if first <= e.chapter <= last and e.event not in excluded]
        if scope == expected
        else []
    )
    for e in active:
        for p in {s.paragraph for q in e.row.citations for s in q.spans}:
            visible[e.chapter, p].append(e)
    names = _aliases(chain, active, people) if scope == expected and people else {}
    variants = _variants(terms, names)
    events = {}
    batches = []
    for chapter, lo, hi in scope:
        v = chain.frames[chapter - 1].version
        for a in range(lo, hi + 1, batch):
            z = min(hi, a + batch - 1)
            edges = []
            hits = []
            unclear = False
            for line in v.paragraphs[a - 1 : z]:
                p = line.number
                if line.end == line.start:
                    continue
                q = v.excerpt(p, 0, p, line.end - line.start)
                edges[1:] = [q]
                choices = _locate(v, q, variants)
                if not choices:
                    for e in visible.get((chapter, p), ()):
                        if e.row.source.spans[0].paragraph == p and _receipt(
                            e, people, terms, view.view.assets
                        ):
                            events[e.event] = None
                            hits.append(e.row.source)
                    continue
                hits.extend(choices)
                exact = len(choices) == len(terms) and all(t.quote in terms for t in choices)
                found = {
                    e.event
                    for e in visible.get((chapter, p), ())
                    if all(_matches(e, r, people, terms) for r in choices)
                }
                if found and exact:
                    events.update(dict.fromkeys(sorted(found)))
                    continue
                linked = {
                    n
                    for name, ids in names.items()
                    if name in q.quote and len(ids) == 1
                    for n in ids
                }
                unclear |= (
                    not exact
                    or not people <= linked
                    or any(len(ids) > 1 and w in q.quote for w, ids in names.items())
                    or bool(re.search("未曾|没有|尚未|并未|否认|准备|打算|传闻|听说|答应", q.quote))
                )
            batches.append(Batch(chapter, a, z, tuple(edges), tuple(hits), unclear))

    def result(status, doubt=None):
        return Report(
            snapshot,
            receipt,
            first,
            last,
            index,
            complete,
            tuple(batches),
            status,
            tuple(events) if status == "有证" else (),
            doubt,
        )

    if scope != expected:
        return result("权限不足")
    if (
        complete
        and literal
        and not any(_contains(chain.frames[ch - 1].version, literal) for ch, _, _ in scope)
    ):
        return result("未写明")
    if events:
        return result("有证")
    hits = [q for row in batches for q in row.hits]
    if not literal and hits and len(hits) == len(terms) and not any(b.ambiguous for b in batches):
        q = hits[0]
        ch, p = q.source.local_id, q.spans[0].paragraph
        stop = len(chain.frames[ch - 1].version.paragraphs)
        return result(
            "漏记",
            Doubt(
                "漏记",
                "是否漏记" + "、".join(terms) + "？",
                (),
                ((ch, max(1, p - 1), min(stop, p + 1)),),
            ),
        )
    return result("待核" if complete or hits else "未到期")
