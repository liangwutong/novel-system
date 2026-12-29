"""N02. Reconstruct the dated speech and reception edges from selected V01 occurrences."""

import re
from collections import defaultdict
from dataclasses import dataclass, replace

from novel.core.material import Citation, Domain, RecordRef
from novel.core.material.model import check, number
from novel.memory.replay import frames
from novel.memory.replay.projection import perception, project
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


@dataclass(frozen=True, slots=True, repr=False)
class Receipt:
    person: int
    quote: Citation
    name: str


@dataclass(frozen=True, slots=True, repr=False)
class Speech:
    event: int
    day: int | None
    speaker: int | None
    name: str
    words: str
    source: str
    citation: Citation
    intended: tuple[int, ...]
    heard: tuple[Receipt, ...]
    unverified: tuple[int, ...]
    original: bool
    parent: int | None = None
    possible: tuple[int, ...] = ()
    modified: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class Finding:
    status: str
    evidence: tuple[int, ...] = ()


def _actor(e, role):
    ids = {p.entity for p in e.parties if p.role == role}
    return next(iter(ids)) if len(ids) == 1 else None


def _exact(version, quotes, text):
    hits = {
        m
        for q in quotes
        for s in q.spans
        for m in version.locate(s.paragraph, text, within=q).candidates
    }
    return hits.pop() if len(hits) == 1 else None


def _confirmed(event):
    item = event.row.item
    detail = item.附项
    # Only a direct, adjudicated finding can establish or deny a proposition.
    if (
        item.后态 not in ("已确认", "明确否定")
        or not _actor(event, "主体")
        or detail.结果 in ("待证", "无", "未说明")
    ):
        return False
    negative = item.后态 == "明确否定"
    verb = "并非|并不是|并未|不是" if negative else ""
    pattern = (
        re.escape(item.主体)
        + r"(?:亲自|当场|已经|已)?"
        + re.escape(detail.动作)
        + r"了?(?:"
        + verb
        + ")"
        + re.escape(detail.结果)
        + r"[。！.]?"
    )
    return bool(re.fullmatch(pattern, event.row.source.quote))


def _heard(version, event, words):
    """Only an exact fragment of this occurrence is safe to disclose."""
    confirmed = []
    missing = []
    for p in event.parties:
        if not p.entity or p.role != "感知者":
            continue
        if not perception(event, p, words):
            missing.append(p.entity)
            continue
        hit = _exact(version, event.row.citations, p.text)
        if hit is None and p.text != words:
            # A literal account of a mishearing may repeat the fragment in narration.
            utterance = _exact(version, event.row.citations, words)
            if utterance:
                hit = _exact(version, (utterance,), p.text)
        if not hit:
            missing.append(p.entity)
            continue
        confirmed.append(Receipt(p.entity, hit, p.name))
    return tuple(confirmed), tuple(missing)


def _due(moment, day):
    return day is None or (moment is not None and moment <= day)


def _terms(text):
    return {w[i : i + 2] for w in re.findall(r"\w{2,}", text) for i in range(len(w) - 1)}


def _priorities(rows, focus, person, selected):
    """Rank entire receipts, then restore the story order of the chosen evidence."""
    task = _terms(focus if isinstance(focus, str) else " ".join(focus))

    latest = next(reversed(rows), None)
    changes = {}

    # Selection sees only the audience's portion of each message. A correction
    # is a reason to re-read the exchange, never evidence that it was truthful.
    def priority(index):
        e, text = rows[index]
        match = len(task & _terms(text)) if task else 0
        involved = person is None or any(p.entity == person and p.role != "提及" for p in e.parties)
        changed = bool(re.search("更正|改口|作废|取消|撤回|说错|改为|改成|改期|临时|不再", text))
        topic = e.row.item.对象
        if changed and topic in text:
            changes[topic] = max(changes.get(topic, -1), index)
        promise = bool(re.search("承诺|答应|约定|说好|发誓|答允", text))
        return (involved, index == latest, changed, bool(match), promise, match, index)

    for i in sorted(rows, key=priority, reverse=True):
        e, text = rows[i]
        topic = e.row.item.对象
        # If even the explicit correction would not fit, do not supply only
        # the obsolete notice on that named subject. Other messages still fit.
        change = changes.get(topic)
        if change is not None and change > i and topic in text and change not in selected:
            continue
        yield i


class Trace:
    """One immutable book revision and narrative cutoff. No external index or mutable history."""

    def __init__(self, projection, versions):
        self._events = {}
        self._talk = {}
        self._truth = defaultdict(list)
        self._stances = defaultdict(list)
        self._visible = defaultdict(list)
        witnessed = defaultdict(list)
        # The input already enforces the reader cutoff. Story order can differ from reading order.
        for e in projection.events:
            item = e.row.item
            version = versions[e.chapter]
            check(
                version.text.source.domain is Domain.FINAL
                and version.text.source.owner_id == projection.view.basis.book
                and version.text.source.local_id == e.chapter
                and e.event not in self._events,
                "wrong_knowledge_source",
            )
            for q in e.row.citations:
                version.verify(q)
            self._events[e.event] = e
            d = item.附项
            if item.种类 == "知情":
                person = _actor(e, "知情者")
                if person:
                    self._stances[person, d.命题].append(e)
                    if d.途径 in ("拆信查阅", "读信", "查阅") and re.search(
                        re.escape(item.主体)
                        + r"(?:拆信[，,]?)?(?:读到|看到|查阅了)[“「]?"
                        + re.escape(d.命题),
                        e.row.source.quote,
                    ):
                        q = _exact(version, (e.row.source,), d.命题)
                        if q:
                            self._visible[person].append((e, q, None))
            elif item.种类 == "称谓":
                if d.场合 not in ("未说明", "待证") and _actor(e, "主体") and _actor(e, "所指"):
                    for seen in _heard(version, e, d.新称)[0]:
                        if seen.quote.quote == d.新称:
                            self._visible[seen.person].append((e, seen.quote, d.场合))
            elif item.种类 == "行动":
                if _confirmed(e):
                    self._truth[d.结果].append(e)
            elif item.种类 == "言语":
                row = self._speech(e, version, witnessed)
                self._talk[e.event] = row
                for seen in row.heard:
                    witnessed[seen.person].append((row, seen.quote.quote))
                    self._visible[seen.person].append((e, seen.quote, None))

    def _speech(self, e, version, witnessed):
        item = e.row.item
        d = item.附项
        actor = _actor(e, "主体")
        people = tuple(dict.fromkeys(p.entity for p in e.parties if p.role == "听者" and p.entity))
        heard, missing = _heard(version, e, d.命题)
        original = d.来源 in ("本人发言", "本人亲述", "亲口")
        edges = {}
        if actor and not original and d.来源 not in ("待证", "未说明"):
            for prev, words in witnessed[actor]:
                named = bool(
                    prev.speaker and prev.name in d.来源 and prev.name in e.row.source.quote
                )
                if named or d.来源 == "转述" and words == d.命题:
                    edges[prev.event] = words
        parent = None
        if len(edges) == 1 and e.moment is not None:
            ref = next(iter(edges))
            if self._talk[ref].day is not None:
                parent = ref
        return Speech(
            e.event,
            e.moment,
            actor,
            item.主体,
            d.命题,
            d.来源,
            e.row.source,
            people,
            heard,
            missing,
            original,
            parent,
            () if parent else tuple(edges),
            bool(parent and edges[parent] != d.命题),
        )

    def chain(self, event):
        result = {}
        while event and event not in result:
            check(event in self._talk, "unknown_utterance")
            result[event] = None
            event = self._talk[event].parent
        return tuple(result)

    def bases(self, events):
        found = {}
        for n in events:
            root = self.chain(n)[-1]
            if self._talk[root].original:
                found[root] = None
        return tuple(found)

    def private(self, words, *, day=None):
        return tuple(s for s in self._talk.values() if s.words == words and _due(s.day, day))

    def disclosures(self, words):
        return tuple(
            sorted(
                (s.citation for s in self.private(words)),
                key=lambda q: (q.source.local_id, q.spans[-1].paragraph, q.spans[-1].end),
            )
        )

    def received(self, person, words, *, day=None):
        number(person, 1)
        ids = tuple(
            e.event
            for e, q, occasion in self._visible.get(person, ())
            if occasion is None and q.quote == words and _due(e.moment, day)
        )
        return Finding("确立命题" if ids else "依据不足", ids)

    def fact(self, words, *, day=None):
        records = [e for e in self._truth.get(words, ()) if _due(e.moment, day)]
        if not records:
            return Finding("依据不足")
        point = max((r.moment for r in records if r.moment is not None), default=None)
        current = tuple(e for e in records if e.moment in (None, point))
        states = {e.row.item.后态 for e in current}
        return Finding(
            "证据相斥" if len(states) > 1 else "确立命题" if "已确认" in states else "明确否定",
            tuple(e.event for e in current),
        )

    def stances(self, person, words, *, day=None):
        number(person, 1)
        return tuple(
            e.row.item.附项.态度
            for e in self._stances.get((person, words), ())
            if _due(e.moment, day)
        )

    def planning(self, *, limit=3600, focus=(), person=None):
        """Keep attribution, epistemic level and quotation together in P07."""
        number(limit)
        groups = {}
        rows = {
            i: (e, e.row.source.quote)
            for i, e in enumerate(self._events.values())
            if e.row.item.种类 in ("言语", "称谓", "知情")
        }
        for i in _priorities(rows, focus, person, groups):
            e, _ = rows[i]
            item = e.row.item
            if item.种类 == "言语":
                s = self._talk[e.event]
                detail = dict(
                    发言者=s.speaker,
                    自述来源=s.source,
                    原话事件=s.parent,
                    待核来源=s.possible,
                    改述=s.modified,
                    预期听者=s.intended,
                    实收=[(p.person, p.quote.quote) for p in s.heard],
                    无法确定接收范围=s.unverified,
                )
                fragments = [p.person for p in s.heard if p.quote.quote != s.words]
                if fragments:
                    detail["仅听片段"] = fragments
            elif item.种类 == "称谓":
                detail = dict(
                    发言者=_actor(e, "主体"),
                    所指=_actor(e, "所指"),
                    场合=item.附项.场合,
                    新称=item.附项.新称,
                )
            elif item.种类 == "知情":
                detail = dict(
                    人物=_actor(e, "知情者"),
                    理解=item.附项.命题,
                    立场=item.附项.态度,
                    途径=item.附项.途径,
                )
            q = e.row.source
            body = canonical(
                dict(
                    事件=e.event,
                    章=e.chapter,
                    时点=e.moment or "未明",
                    性质=item.种类,
                    仅证传达或认知=detail,
                )
            )
            size = len(body) + len(q.quote)
            if size > limit:
                continue
            limit -= size
            ref = RecordRef(q.source.owner_id, "传播", e.event, e.memory)
            groups[i] = tuple(
                Block("称谓与所知", text, src, "private", e.chapter, audience=("P07",))
                for text, src in ((body, ref), (q.quote, q))
            )
        return tuple(b for i in sorted(groups) for b in groups[i])

    def scene(
        self, person, role, *, day=None, occasion=None, limit=2000, focus=(), undated_chapter=None
    ):
        """The writer and public planner may re-read exactly the same words."""
        check(role in ("P08", "W04"), "wrong_knowledge_role")
        slot = "新消息与来源" if role == "P08" else "本书原段"
        return tuple(
            replace(b, slot=slot, audience=(role,))
            for b in self.public(
                person,
                day=day,
                occasion=occasion,
                limit=limit,
                focus=focus,
                undated_chapter=undated_chapter,
            )
        )

    def public(
        self,
        person,
        *,
        day=None,
        occasion=None,
        limit=2000,
        focus=(),
        undated_chapter=None,
        since=None,
    ):
        number(person, 1)
        number(limit)
        heard = [
            (e, q, where)
            for e, q, where in self._visible.get(person, ())
            if _due(e.moment, day)
            and (undated_chapter is None or (e.chapter == undated_chapter and e.moment is None))
            and (since is None or (e.chapter, q.spans[0].paragraph) >= since)
        ]
        selected = {}
        # Reserve the latest witnessed form of address *before* a long speech
        # can stop the history scan. Never fall back to a shorter obsolete name.
        if occasion:
            seen = set()
            for i in reversed(range(len(heard))):
                e, q, where = heard[i]
                if where != occasion:
                    continue
                pair = (_actor(e, "主体"), _actor(e, "所指"))
                if pair in seen:
                    continue
                seen.add(pair)
                if len(q.quote) <= limit:
                    selected[i] = (e, q)
                    limit -= len(q.quote)
        rows = {i: (e, q.quote) for i, (e, q, where) in enumerate(heard) if not where}
        for i in _priorities(rows, focus, None, selected):
            e, q, _ = heard[i]
            if len(q.quote) <= limit:
                selected[i] = (e, q)
                limit -= len(q.quote)
        return tuple(
            Block("本书原段", q.quote, q, cutoff=e.chapter, moment=e.moment or 0)
            for _, (e, q) in sorted(selected.items())
        )


def read(c, store, snapshot, *, cutoff=None):
    pages = frames(c, store, snapshot, through=cutoff[0] if cutoff else None)
    p = project(c, snapshot, pages, cutoff=cutoff)
    return Trace(p, {f.chapter: f.version for f in pages})
