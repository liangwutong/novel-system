"""Local C05 comparison. A verified match is a lead, never a publication decision."""

import re
from bisect import bisect_left
from collections import defaultdict, deque
from dataclasses import dataclass
from hashlib import blake2b
from itertools import groupby, islice

from novel.core.material import Citation, Domain, TextVersion
from novel.core.rights import Action, Reader, Reading, Selection, Use, Window
from novel.core.rights.policy import require
from novel.library.ingest import Chunk, Prepared, comparison_char

__all__ = ["Hit", "compare", "fingerprints"]


@dataclass(frozen=True, slots=True)
class Hit:
    kind: str
    size: int
    local: tuple[Citation, ...]
    reading: Reading

    @property
    def external(self) -> Citation:
        return self.reading.citations[0]

    @property
    def version(self) -> str:
        return self.reading.selections[0].grant.catalog


def _hash8(s):
    return int.from_bytes(blake2b(s.encode(), digest_size=8).digest(), "big")


def fingerprints(text: str, *, hash8=_hash8):
    """Winnow normalized codepoints. Equal minima evict older positions."""
    queue = deque()
    previous = -1
    for i in range(len(text) - 7):
        value = hash8(text[i : i + 8])
        if queue and queue[0][0] <= i - 5:
            queue.popleft()
        while queue and queue[-1][1] >= value:
            queue.pop()
        queue.append((i, value))
        if i >= 4 and queue[0][0] != previous:
            previous = queue[0][0]
            yield queue[0]


def _normalize(s):
    return "".join(map(comparison_char, s))


def _positions(text, phrase):
    i = text.find(phrase)
    while i != -1:
        yield i
        i = text.find(phrase, i + 1)


_QUOTES = re.compile(r'“([^”]+)”|「([^」]+)」|『([^』]+)』|"([^"]+)"')


def _project(version, dialogue):
    text, offsets = [], []
    for p in version.paragraphs:
        if p.start == p.end:
            continue
        raw = version.excerpt(p.number, 0, p.number, p.end - p.start).quote
        for i, ch in enumerate(raw):
            norm = comparison_char(ch)
            if norm:
                text.append(norm)
                offsets.append((p.number, i))
        if dialogue is not None:
            for match in _QUOTES.finditer(raw):
                term = _normalize(match[match.lastindex])
                if 1 <= len(term) < 12:
                    dialogue[term].append(bisect_left(offsets, (p.number, match.start())))
    return Chunk(version.text.sha256, "".join(text), tuple(offsets))


def _chapters(source, bounds):
    """Yield one chapter of body at a time. A new run cuts off even punctuation-only gaps."""
    lines = source.edition.catalog.lines
    require(
        bounds.last <= len(lines)
        and bounds.start < lines[bounds.first - 1].length
        and bounds.end <= lines[bounds.last - 1].length,
        "outside_package",
    )
    run = 0
    chapter = start = last = end = 0
    first = None
    for n in range(bounds.first, bounds.last + 1):
        line = lines[n - 1]
        body = source.locations[n - 1].kind == "body"
        gap = line.gap_before or not body
        if first and (gap or line.chapter != chapter):
            yield run, Window(first, start, last, end)
            first = None
        if gap:
            run += 1
        if body and line.length:
            if first is None:
                first, start, chapter = n, bounds.start if n == bounds.first else 0, line.chapter
            last, end = n, bounds.end if n == bounds.last else line.length
    if first:
        yield run, Window(first, start, last, end)


def _stream(source, reader, use, selection):
    for run, bounds in _chapters(source, selection.bounds):
        parts = source.search(reader, use, Selection(selection.grant, bounds))
        for chunk in parts:
            yield run, chunk


def _buffers(group, size):
    # Each buffer includes one query length plus the 11-character overlap.
    # A minimum just before a seam can be selected only after the next input.
    # The winnowing step sees only the previous 11 characters plus this block.
    chars = (
        (ch, pos) for _, chunk in group for ch, pos in zip(chunk.text, chunk.offsets, strict=True)
    )
    prior = ()
    block = tuple(islice(chars, size))
    while block:
        ahead = tuple(islice(chars, size))
        text, offsets = zip(*(prior + block + ahead), strict=True)
        yield "".join(text), offsets, len(prior), len(prior) + len(block)
        prior, block = block, ahead


def _matches(target, source, start, end, index, terms, hash8):
    # A run produces many seeds on one diagonal. Extend each maximal pair only once.
    seen = {}
    base = max(0, start - 11)
    for pos, key in fingerprints(source[base:end], hash8=hash8):
        right = pos + base
        for left in index.get(key, ()):
            d = left - right
            if right < seen.get(d, 0) or target[left : left + 8] != source[right : right + 8]:
                continue
            a, b = left, left + 8
            while a and a > d and target[a - 1] == source[a - d - 1]:
                a -= 1
            while b < len(target) and b - d < len(source) and target[b] == source[b - d]:
                b += 1
            seen[d] = b - d
            yield a, b, a - d, b - d, "wording"
    for term, (kind, locations) in terms.items():
        prefix = max(0, start - len(term) + 1)
        for pos in _positions(source[prefix:end], term):
            for i in locations:
                yield i, i + len(term), prefix + pos, prefix + pos + len(term), kind


def _whole_reply(source, reader, use, selection, offsets, x):
    # A single character inside an ordinary word is not a short reply. Check
    # possible standalone cases against the permitted original punctuation.
    p, i = offsets[x]
    if (x > 0 and offsets[x - 1] == (p, i - 1)) or (
        x + 1 < len(offsets) and offsets[x + 1] == (p, i + 1)
    ):
        return False
    w = selection.bounds
    start = w.start if p == w.first else 0
    end = w.end if p == w.last else source.edition.catalog.lines[p - 1].length
    if not start < i < end - 1:
        return False
    part = Selection(selection.grant, Window(p, start, p, end))
    raw = reader.prepare(use, (part,)).citations[0].quote
    return any(
        m.start() < i - start < m.end() and len(_normalize(m[0])) == 1
        for m in _QUOTES.finditer(raw)
    )


def _local_quote(version, chunk, start, end):
    w = chunk.window(start, end)
    return version.excerpt(w.first, w.start, w.last, w.end)


def compare(
    local: TextVersion,
    source: Prepared,
    reader: Reader,
    use: Use,
    selection: Selection,
    *,
    previous: TextVersion | None = None,
    names=(),
    common=(),
    hash8=_hash8,
) -> tuple[Hit, ...]:
    """Compare a plan or one current chapter against one authorized edition and interval."""
    require(use.mode == Action.COMPARE and use.receiver is None, "local_compare_required")
    require(selection.grant.catalog == source.version, "wrong_edition")
    own = local.text.source
    require(own.domain != Domain.EXTERNAL, "wrong_book")
    dialogue = defaultdict(list)
    current = _project(local, dialogue)
    before = 0
    text = current.text
    if previous is not None:
        previous.text.source.check_scope(own.owner_id, final_evidence=True)
        prior = _project(previous, None)
        before = len(prior.text)
        text = prior.text + text
    index = defaultdict(list)
    cut = max(0, before - 11)
    for p, key in fingerprints(text[cut:], hash8=hash8):
        index[key].append(p + cut)
    common = {_normalize(t) for t in common}
    terms = {
        t: ("dialogue", tuple(before + i for i in positions)) for t, positions in dialogue.items()
    }
    for name in names:
        term = _normalize(name)
        if term and term in text:
            terms[term] = ("name", tuple(_positions(text, term)))
    hits = {}
    evidence = {}
    stream = _stream(source, reader, use, selection)
    for _, group in groupby(stream, key=lambda x: x[0]):
        for outside, offsets, start, end in _buffers(group, len(text) + 11):
            for a, b, x, y, kind in _matches(text, outside, start, end, index, terms, hash8):
                if b <= before:
                    continue
                p, i = offsets[x]
                q, j = offsets[y - 1]
                bounds = Window(p, i, q, j + 1)
                key = a, b, p, i, q, j
                if key in hits:
                    continue
                if kind == "dialogue" and b - a == 1:
                    if not _whole_reply(source, reader, use, selection, offsets, x):
                        continue
                    kind = "common"
                if bounds not in evidence:
                    evidence[bounds] = reader.prepare(use, (Selection(selection.grant, bounds),))
                reading = evidence[bounds]
                head = (_local_quote(previous, prior, a, before),) if a < before else ()
                citations = head + (_local_quote(local, current, max(a - before, 0), b - before),)
                phrase = _normalize("".join(c.quote for c in citations))
                require(phrase == _normalize(reading.citations[0].quote), "changed_quote")
                hits[key] = Hit("common" if phrase in common else kind, b - a, citations, reading)
    return tuple(hits[k] for k in sorted(hits))
