"""E04. Repetition is a question about the book, never evidence of external copying."""

import re
from dataclasses import asdict, dataclass

from novel.core.material import Citation, Domain
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.library.fingerprint import fingerprints
from novel.library.ingest import comparison_char


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    reason: str
    citations: tuple[Citation, ...]
    retained: bool = False


def _mark(reason, *quotes, retained=False):
    return Question(fingerprint([reason, [asdict(q) for q in quotes]]), reason, quotes, retained)


def _projection(doc):
    text = []
    positions = []
    for p in doc.paragraphs:
        if p.start == p.end:
            continue
        line = doc.excerpt(p.number, 0, p.number, p.end - p.start).quote
        for i, ch in enumerate(line):
            folded = comparison_char(ch)
            if folded:
                text.append(folded)
                positions.append((p.number, i))
    return "".join(text), positions


def _excerpt(version, positions, start, end):
    p, i = positions[start]
    q, j = positions[end - 1]
    return version.excerpt(p, i, q, j + 1)


def _matches(current, prior, index):
    # A fingerprint locates a seed. Extend one diagonal to a maximal non-overlapping pair.
    text, offsets = current
    old, places = prior
    same = prior is current
    seen = {}
    for a, h in fingerprints(old):
        for b in index.get(h, ()):
            d = b - a
            if (same and d < 12) or a < seen.get(d, 0) or old[a : a + 8] != text[b : b + 8]:
                continue
            i, j = a, a + 8
            while i > 0 and i + d > 0 and old[i - 1] == text[i + d - 1]:
                i -= 1
            while j < len(old) and j + d < len(text) and old[j] == text[j + d]:
                j += 1
            seen[d] = j
            if same:
                j = min(j, i + d)
            if j - i >= 12:
                yield (places, i, j), (offsets, i + d, j + d)


_RECALL = re.compile(r"(?:想起|回想|记得|回忆|转述|复述|引述|重读|重提|回忆起)[^。！？]{0,32}$")
_BOUNDARY = re.compile(
    r"^(?:第[零〇一二三四五六七八九十百千万\d]+[卷章回].*|全书完[！。]?|正文完[！。]?|大结局|(?:数|[一二三四五六七八九十百千万\d]+)年[之以]?后[，。].*)$"
)


def _retention(doc, q):
    first, last = q.spans[0], q.spans[-1]
    end = doc.paragraphs[last.paragraph - 1]
    line = doc.excerpt(first.paragraph, 0, last.paragraph, end.end - end.start)
    prior = line.quote[: first.start]
    if _RECALL.search(prior):
        return _mark("有回顾或转述依据", q, line, retained=True)
    tail = line.quote[first.start + len(q.quote) :]
    if re.search(
        r"(?:原话|引文|原文|曾说|照念|原句)[^。！？]{0,12}[“「『]$", prior
    ) and tail.lstrip("，。？！…").startswith(("”", "」", "』")):
        return _mark("有明示引语边界", q, line, retained=True)


def _events(rows):
    for record in sorted(
        rows, key=lambda r: (r.source.spans[-1].paragraph, r.source.spans[-1].end)
    ):
        x = record.item
        if x.种类 == "知情":
            yield (x.种类, x.主体, x.附项.命题, x.附项.态度), record
        elif x.种类 == "言语":
            for observer in x.感知者:
                yield ("接收", observer.原称, x.附项.命题, observer.所见所闻), record
        elif x.种类 in ("行动", "物件", "约定") and x.后态 != "待证":
            kind = {"行动": "动作", "物件": "事项", "约定": "性质"}[x.种类]
            yield (x.种类, x.主体, x.对象, getattr(x.附项, kind), x.后态), record


def history(c, store, snapshot):
    """The approved rows and the words being compared come from the same lock."""
    if not snapshot.last_chapter:
        return ()
    from novel.memory.replay.ledger import frames
    from novel.memory.transfer import Chapter

    return tuple(
        Chapter(
            f.chapter, f.version, tuple(r for _, kind, r in f.rows if kind == "change"), f.moment
        )
        for f in frames(c, store, snapshot)
    )


def scan(version, changes, *, history=()):
    """history yields final TextVersion and its approved changes in chapter order."""
    source = version.text.source
    check(source.domain == Domain.CANDIDATE, "draft_required")
    current = _projection(version)
    index = {}
    for i, h in fingerprints(current[0]):
        index.setdefault(h, []).append(i)
    marks = {}

    def record(flag):
        marks.setdefault(flag.id, flag)

    def wording(doc, other):
        for first, second in _matches(current, other, index):
            before = _excerpt(doc, *first)
            now = _excerpt(version, *second)
            reason = _retention(version, now)
            if reason:
                record(_mark(reason.reason, before, *reason.citations, retained=True))
            else:
                record(_mark("核重放边界与后续反应", before, now))

    known = {}
    for doc, rows in history:
        doc.text.source.check_scope(source.owner_id, final_evidence=True)
        wording(doc, _projection(doc))
        for key, r in _events(rows):
            doc.verify(r.source)
            known.setdefault(key, r.source)
    wording(version, current)
    for p in version.paragraphs:
        if p.end > p.start:
            q = version.excerpt(p.number, 0, p.number, p.end - p.start)
            if _BOUNDARY.fullmatch(q.quote.strip()):
                record(_mark("核章界、时间或终局许可", q))
    for key, r in _events(changes):
        first = known.setdefault(key, r.source)
        if first == r.source:
            continue
        mode = "核首次接收与披露层次" if key[0] in ("接收", "知情") else "核同一经过是否再次起笔"
        # A demonstrable recap keeps the first occurrence and the changed context.
        cue = _retention(version, r.source)
        if cue:
            record(_mark(cue.reason, first, *cue.citations, retained=True))
        else:
            record(_mark(mode, first, r.source))
    return tuple(marks.values())
