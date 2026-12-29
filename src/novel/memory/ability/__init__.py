"""N04: a book-local projection of V02-checked performances, not an entitlement ledger."""

from collections import defaultdict
from dataclasses import dataclass

from novel.core.material import Citation, Span
from novel.core.material.model import check, number
from novel.memory.continuity import _inside
from novel.memory.replay import frames
from novel.memory.replay.projection import Event, project
from novel.planning.parties import Matter, Proof, assess
from novel.prompts.compile import Block

_CONDITIONS = ("器具", "环境", "成本", "持续", "限制")
_UNKNOWN = ("", "待证", "未明", "未说明")


@dataclass(frozen=True, repr=False)
class Experience:
    event: Event
    actor: int | None
    target: int | None
    candidates: tuple[int, ...]
    support: dict[str, Citation]
    required: dict[str, tuple[Citation, ...]]

    @property
    def phase(self):
        return self.event.row.item.附项.阶段

    @property
    def matter(self):
        d = self.event.row.item.附项
        return Matter(
            "能力",
            f"实体{self.actor}",
            f"实体{self.target}",
            d.能力原称,
            tuple(getattr(d, k) for k in _CONDITIONS),
        )

    @property
    def disputed(self):
        """A positive but unsupported claim needs review. An explicit unknown is not a claim."""
        d = self.event.row.item.附项
        if d.阶段 == "掌握" and d.结果 in ("单次", "成功", "一次成功", "失败", "受阻", "自称掌握"):
            return True
        bound = {q for values in self.required.values() for q in values}
        return any(q not in bound for q in self.event.row.requirements) or any(
            getattr(d, k) not in _UNKNOWN and k not in self.support
            for k in ("能力原称", *_CONDITIONS, "结果")
        )

    @property
    def strength(self):
        """V02 decides semantics; here a missing binding or unsupported scope can only weaken it."""
        d = self.event.row.item.附项
        if not self.actor or not self.target or self.event.moment is None:
            return "待证"
        if self.disputed or any(k not in self.support for k in ("能力原称", *_CONDITIONS, "结果")):
            return "待证"
        if d.阶段 == "掌握":
            return "证实"
        if d.阶段 == "使用":
            return {"成功": "单次", "失败": "失败", "受阻": "受阻"}.get(d.结果, "待证")
        if d.阶段 == "失效" and d.结果 == "能力失效":
            return "否决"
        return "待证"


def _entry(event, options):
    def identity(role):
        ids = {p.entity for p in event.parties if p.role == role}
        return next(iter(ids)) if len(ids) == 1 else None

    actor = identity("主体")
    row = event.row
    support = {}
    required = {}
    for field in ("能力原称", *_CONDITIONS, "结果"):
        value = getattr(row.item.附项, field)
        if value in _UNKNOWN:
            continue
        if q := next((q for q in row.citations if value in q.quote), None):
            support[field] = q
        if field in _CONDITIONS:
            evidence = tuple(q for q in row.requirements if value in q.quote)
            if evidence:
                required[field] = evidence
    return Experience(
        event, actor, identity("对象"), () if actor else tuple(sorted(options)), support, required
    )


class Index:
    """One narrative prefix, reusable across different story clocks. No search tags required."""

    def __init__(self, snapshot, pages, projection, candidates):
        self.snapshot = snapshot
        self.pages = pages
        self._events = {}
        self._by = defaultdict(set)
        for e in (*projection.events, *projection.unresolved):
            if e.event in self._events or getattr(e.row.item, "种类", None) != "能力":
                continue
            x = _entry(e, candidates.get(e.event, ()))
            self._events[e.event] = x
            for k, v in (("actor", x.actor), ("target", x.target), ("name", x.matter.effect)):
                self._by[k, v].add(e.event)

    def history(self, *, actor=None, target=None, name=None, through=None, event=None):
        if through is not None:
            number(through)
        filters = []
        for k, v in (("actor", actor), ("target", target), ("name", name)):
            if v is not None:
                if k != "name":
                    number(v, 1)
                filters.append(self._by.get((k, v), set()))
        if event is not None:
            number(event, 1)
            filters.append({event} & self._events.keys())
        ids = set.intersection(*filters) if filters else self._events.keys()
        entries = (self._events[i] for i in ids)
        return tuple(
            sorted(
                (
                    x
                    for x in entries
                    if through is None or x.event.moment is not None and x.event.moment <= through
                ),
                key=lambda x: (
                    x.event.moment is None,
                    x.event.moment,
                    x.event.position,
                    x.event.event,
                ),
            )
        )

    def corrections(self):
        return tuple(x for x in self.history() if x.disputed)

    def _source(self, x, materials):
        e = x.event
        if materials is None:
            return f"事件{e.event}"
        for key, clip in materials.items():
            if all(_inside(q, (clip,)) for q in (*e.row.citations, *e.row.requirements)):
                self.pages[e.chapter - 1].version.verify(clip)
                return key
        raise ValueError("missing_ability_source")

    def _records(self, question, materials, memory=None):
        number(question.day)
        keys = {n.key for n in question.needs}
        if question.proposal:
            keys.add(question.proposal.matter.key)
        records = []
        active = defaultdict(list)
        for x in self.history(through=question.day):
            e = x.event
            if not x.actor or not x.target or x.matter.key not in keys:
                continue
            if memory is not None and e.memory > memory:
                continue
            source = self._source(x, materials)
            d = e.row.item.附项
            key = x.matter
            status = x.strength
            label = f"事件{e.event}"
            # Only an actual change of skill in exactly this scope supersedes earlier proof.
            overrides = ()
            if status in ("证实", "否决"):
                overrides = tuple(active.pop(key, ()))
            if status in ("证实", "单次", "否决"):
                active[key].append(label)
            records.append(
                Proof(
                    source,
                    label,
                    key,
                    e.moment,
                    status,
                    sites=(d.环境,),
                    overrides=overrides,
                    detail=f"{d.阶段}·{d.结果}；必要条件另证：" + ("、".join(x.required) or "未证"),
                )
            )
        return tuple(records)

    def p05(self, question, materials):
        """Bind the H12 facts, including contrary evidence, to the actual H09 inputs."""
        check(materials is not None, "missing_ability_source")
        return self._records(question, materials)

    def p07(self, question):
        check(question.needs, "missing_ability_need")
        return assess(question, self._records(question, None))

    def invalidated(self, previous_memory, pending):
        """F01 receives only dependencies that stopped holding at their own planned dates."""
        number(previous_memory)
        check(previous_memory <= self.snapshot.memory, "future_memory")
        return tuple(
            action
            for action, q in pending.items()
            if assess(q, self._records(q, None, previous_memory)).ready and not self.p07(q).ready
        )

    def p08(self, view, events):
        """Present only complete granted text. No private stage, missing condition or label."""
        check(
            view.snapshot == self.snapshot
            and view.role == "P08"
            and view.allowed is not None
            and view.cutoff == len(self.pages),
            "wrong_ability_scope",
        )
        number(view.day)
        number(view.viewpoint, 1)
        granted = {}
        for interval in view.allowed:
            if interval.day is None or interval.learned is None:
                continue
            if not interval.day <= interval.learned <= view.day:
                continue
            ch, p = interval.position
            check(
                1 <= ch <= view.cutoff and interval.position not in granted, "wrong_ability_scope"
            )
            page = self.pages[ch - 1]
            if page.day_at(p) not in (None, interval.day):
                continue
            check(1 <= p <= len(page.version.paragraphs), "wrong_ability_scope")
            base = page.version.paragraphs[p - 1]
            stop = interval.stop if interval.stop is not None else base.end - base.start
            granted[ch, p] = (interval.learned, page.version.cite((Span(p, interval.start, stop),)))
        shown = []
        for i in dict.fromkeys(events):
            number(i, 1)
            check(i in self._events, "missing_ability_event")
            e = self._events[i].event
            if e.moment is None or e.moment > view.day:
                continue
            clips = tuple(q for learned, q in granted.values() if e.moment <= learned)
            for q in (*e.row.citations, *e.row.requirements):
                if _inside(q, clips) and not _inside(q, shown):
                    shown.append(q)
        return tuple(
            Block("起点", q.quote, q, cutoff=view.cutoff, moment=view.day, audience=("P08",))
            for q in shown
        )


def read(c, store, snapshot, *, cutoff=None):
    pages = frames(c, store, snapshot, through=None if cutoff is None else cutoff[0])
    projection = project(c, snapshot, pages, cutoff=cutoff)
    options = defaultdict(set)
    for event, entity in c.execute(
        """SELECT p.event_id, o.entity_id FROM event_participants p
           JOIN chapter_mention_options o USING(book_id,mention_id)
           WHERE p.book_id=? AND p.chapter<=? AND p.role='主体'""",
        (snapshot.book_id, len(pages)),
    ):
        options[event].add(entity)
    return Index(snapshot, pages, projection, options)
