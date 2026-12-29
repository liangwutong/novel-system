"""H03. A disposable occurrence index over one signed prefix. It grants no visibility."""

import json
from collections import defaultdict
from dataclasses import dataclass

from novel.core.material import Citation, Domain, Versions
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.memory import continuity, transfer
from novel.memory.replay.projection import Event, Knowledge
from novel.memory.search.model import View
from novel.prompts.compile import Block
from novel.workflow import graph


@dataclass(frozen=True, slots=True)
class Scene:
    speaker: int
    listener: int
    target: int
    occasion: str
    stage: str = ""
    mode: str = "当面"
    others: tuple[int, ...] = ()
    office: tuple[str, str] | None = None

    def __post_init__(self):
        for n in (self.speaker, self.listener, self.target, *self.others):
            number(n, 1)
        check(
            self.mode in ("当面", "转述", "心声", "旁白") and self.occasion.strip(), "wrong_scene"
        )


@dataclass(frozen=True, repr=False)
class Side:
    experiences: tuple[Event, ...]
    knowledge: tuple[Knowledge, ...]
    position: transfer.view.Change | None
    travel: transfer.view.Change | None
    attributes: tuple
    intentions: tuple
    possessions: tuple
    resources: tuple
    qualifications: tuple
    agreements: tuple[Event, ...]
    gaps: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class Reunion:
    contact: Event | None
    exchange: Event | None
    similar: Event | None
    speaker: Side
    listener: Side


@dataclass(frozen=True, repr=False)
class Sample:
    quote: Citation
    reply: Citation | None = None
    stage: str = ""
    masked: bool = False


@dataclass(frozen=True, repr=False)
class Passage:
    address: Citation | None
    samples: tuple[Sample, ...]
    past: tuple[Citation, ...]
    news: tuple[Citation, ...]
    day: int
    cutoff: int

    def blocks(self):
        """Only original text, never labels, entity keys, scores or a private gap."""
        items = [("起点", q) for q in self.past]
        for sample in self.samples:
            for q in (sample.quote, sample.reply):
                if q:
                    items.append(("声音", q))
        if self.address and not any(_overlaps(self.address, q) for _, q in items):
            items.append(("称谓", self.address))
        items.extend(("新消息与来源", q) for q in self.news)
        return tuple(
            Block(slot, q.quote, q, cutoff=self.cutoff, moment=self.day, audience=("P08",))
            for slot, q in items
        )


def _overlaps(a, b):
    return a.source == b.source and any(
        x.paragraph == y.paragraph and x.start < y.end and y.start < x.end
        for x in a.spans
        for y in b.spans
    )


def _ids(e, *roles):
    return {p.entity for p in e.parties if p.entity and p.role in roles}


def _one(e, role):
    ids = {p.entity for p in e.parties if p.role == role}
    return next(iter(ids)) if len(ids) == 1 else None


def _mode(e):
    if e.row.item.种类 == "称谓":
        return "当面"
    if e.row.item.种类 == "言语":
        return {"当面": "当面", "直接": "当面", "转述": "转述", "心声": "心声"}.get(
            e.row.item.附项.来源
        )


class Index:
    def __init__(self, snapshot: Versions, chain, voices):
        self.snapshot = snapshot
        self.chain = chain
        self.voices = voices
        self.by_person = defaultdict(list)
        self.turns = defaultdict(list)
        self.present = {}
        self.dialogue = {}
        self.order = {}
        for i, e in enumerate(chain.projection.events):
            self.order[e.event] = i
            direct = _ids(e, "主体", "知情者", "交出方", "接收方")
            heard = _ids(e, "听者")
            if _mode(e) == "当面":
                direct.update(heard)
            elif e.row.item.种类 == "关系":
                direct.update(_ids(e, "对象"))
            self.dialogue[e.event] = (
                direct if e.row.item.种类 in ("称谓", "言语", "物件") else set()
            )
            self.present[e.event] = direct | _ids(e, "感知者")
            for person in direct | heard | _ids(e, "感知者", "对象"):
                self.by_person[person].append(e)
            if (mode := _mode(e)) and (speaker := _one(e, "主体")):
                for listener in {speaker} if mode == "心声" else heard:
                    self.turns[speaker, listener, mode].append(e)

    def _side(self, person, start):
        p = self.chain.projection
        key = f"实体{person}"
        current = p.view
        events = tuple(
            e
            for e in self.by_person.get(person, ())
            if self.order[e.event] > start
            and person in _ids(e, "主体", "交出方", "接收方", "知情者")
        )
        knowledge = tuple(
            k
            for k in p.known(person)
            if (k.event is None and start < 0)
            or (k.event is not None and self.order[k.event] > start)
        )
        gaps = []
        if key not in current.positions:
            gaps.append("所在待核")
        if not knowledge:
            gaps.append("期间获知待核")
        if start < 0:
            gaps.append("未见直接交流")
        return Side(
            events,
            knowledge,
            current.positions.get(key),
            current.travel.get(key),
            tuple((k, v) for k, v in current.attributes.items() if k[0] == key),
            tuple((k, v) for k, v in current.intentions.items() if k[0] == key),
            tuple(i for i in current.periods if i.party == key and i.valid(self.chain.day)),
            tuple((k, v) for k, v in p.resources.items() if k[0] == person),
            tuple((k, v) for k, v in p.qualifications.items() if k[0] == person),
            tuple(e for e in self.chain.agreements if person in _ids(e, "主体", "对象")),
            tuple(gaps),
        )

    def plan(self, scene):
        pair = {scene.speaker, scene.listener}
        rows = self.by_person.get(scene.speaker, ())
        contact = next((e for e in reversed(rows) if pair <= self.present[e.event]), None)
        exchange = next((e for e in reversed(rows) if pair <= self.dialogue[e.event]), None)
        start = self.order[exchange.event] if exchange else -1
        similar = next(
            (
                e
                for e in reversed(self.turns.get((scene.speaker, scene.listener, scene.mode), ()))
                if self._matches(e, scene)
                and getattr(e.row.item.附项, "场合", None) == scene.occasion
            ),
            None,
        )
        return Reunion(
            contact,
            exchange,
            similar,
            self._side(scene.speaker, start),
            self._side(scene.listener, start),
        )

    @staticmethod
    def _matches(e, scene):
        if e.row.item.种类 == "称谓":
            return _one(e, "所指") == scene.target
        return scene.target == scene.listener or _one(e, "对象") == scene.target

    def _quote(self, q):
        src = q.source
        check(
            src.domain is Domain.FINAL
            and src.owner_id == self.snapshot.book_id
            and 1 <= src.local_id <= len(self.chain.frames),
            "wrong_voice_source",
        )
        self.chain.frames[src.local_id - 1].version.verify(q)

    def _stage(self, e, listener, visible):
        speaker = _one(e, "主体")
        for r in reversed(self.by_person[speaker]):
            if r.event not in visible or self.order[r.event] > self.order[e.event]:
                continue
            if (
                r.row.item.种类 == "关系"
                and _one(r, "主体") == speaker
                and _one(r, "对象") == listener
            ):
                detail = r.row.item.附项
                masked = (
                    e.chapter == r.chapter
                    and detail.表现 in {"装作生分", "刻意装生分", "伪装"}
                    and detail.表现 in r.row.source.quote
                )
                return r.row.item.后态, detail.场合, masked
        return "", "", False

    def _reply(self, e, scene, visible):
        for r in self.turns.get((scene.listener, scene.speaker, "当面"), ()):
            if r.event not in visible or r.chapter != e.chapter:
                continue
            start = r.row.source.spans[0]
            end = e.row.source.spans[-1]
            if (start.paragraph, start.start) >= (
                end.paragraph,
                end.end,
            ) and start.paragraph <= end.paragraph + 1:
                return r.row.source

    def _samples(self, scene, scope, visible, omit):
        if scene.mode == "心声" and scope.viewpoint != scene.speaker:
            return ()
        if scene.mode == "旁白":
            # P07 supplies the formal viewpoint; a named actor alone cannot establish it.
            for f in reversed(self.chain.frames):
                voice = self.voices.get(f.chapter)
                if not voice or voice[1:] != (scope.address, scope.viewpoint):
                    continue
                for _, kind, row in reversed(f.rows):
                    q = row.source
                    if kind == "change" and row.item.种类 == "行动" and not omit(q):
                        return (Sample(q),)
            return ()
        choices = []
        for e in self.turns.get((scene.speaker, scene.listener, scene.mode), ()):
            if e.event not in visible or omit(e.row.source):
                continue
            item = e.row.item
            if not self._matches(e, scene):
                continue
            stage, place, masked = self._stage(e, scene.listener, visible)
            occasion = getattr(item.附项, "场合", place)
            if occasion and occasion != scene.occasion:
                continue
            others = {
                p.entity
                for p in e.parties
                if p.name in e.row.source.quote and p.entity in self.present[e.event]
            } - {scene.speaker, scene.listener}
            rank = (
                occasion == scene.occasion,
                not scene.stage or stage == scene.stage,
                others == set(scene.others),
                self.voices.get(e.chapter, ("", ""))[1] == scope.address,
                self.order[e.event],
            )
            reply = self._reply(e, scene, visible) if scene.mode == "当面" else None
            if reply and omit(reply):
                reply = None
            choices.append((rank, Sample(e.row.source, reply, stage, masked)))
        if not choices:
            return ()
        choices.sort(key=lambda x: x[0], reverse=True)
        first = choices[0][1]
        for rank, old in choices[1:]:
            if rank[-1] >= choices[0][0][-1] or old.masked or _overlaps(first.quote, old.quote):
                continue
            if first.masked or first.stage and old.stage and first.stage != old.stage:
                return first, old
        return (first,)

    def writer(self, scene, scope: View, *, seam=(), news=()):
        check(
            scope.snapshot == self.snapshot
            and scope.role == "P08"
            and scope.cutoff == self.snapshot.last_chapter
            and scope.day == self.chain.day
            and scope.day is not None
            and scope.allowed is not None
            and scope.address,
            "wrong_voice_scope",
        )
        for q in seam:
            self._quote(q)
        public = self.chain.visible(scope.viewpoint, allowed=scope.allowed)
        updates = ()
        if news:
            current = self.chain.visible(scope.viewpoint, news=news).news
            check(
                all(n.interval in scope.allowed and n.interval.learned == scope.day for n in news),
                "outside_news_scope",
            )
            updates = tuple(
                dict.fromkeys(q for q in current if not any(_overlaps(q, r) for r in seam))
            )
        # An observation in E13 is a fact about a character, not an H01 grant.
        permitted = {}
        for i in scope.allowed:
            if q := self.chain._excerpt(i):
                check(i.position not in permitted, "ambiguous_slice")
                permitted[i.position] = q

        def omit(q):
            region = tuple(
                permitted[pos]
                for s in q.spans
                if (pos := (q.source.local_id, s.paragraph)) in permitted
            )
            return not continuity._inside(q, region) or any(
                _overlaps(q, r) for r in (*seam, *updates)
            )

        visible = {(p.event, p.citation) for p in public.events if not omit(p.citation)}
        complete = {
            e.event for e in self.chain.projection.events if (e.event, e.row.source) in visible
        }

        proof = public.address(scene.speaker, scene.listener, scene.target, scene.occasion)
        address = proof.citation if proof and not omit(proof.citation) else None
        if scene.mode != "当面":
            address = None
        if scene.office:
            org, title = scene.office
            held = self.chain.projection.qualifications.get((scene.target, "任职", org, title))
            if not held or held.event not in complete:
                return Passage(None, (), (), updates, scope.day, scope.cutoff)
            # A renewed term cannot promote a former mention to evidence for this title.
            complete = {n for n in complete if self.order[n] >= self.order[held.event]}
            if proof and self.order[proof.event] < self.order[held.event]:
                address = None
        samples = self._samples(scene, scope, complete, omit)
        seen = [q for sample in samples for q in (sample.quote, sample.reply) if q]
        if address:
            seen.append(address)
        past = []
        for p in (*public.pending, *reversed(public.events)):
            q = p.citation
            if omit(q) or any(_overlaps(q, s) for s in seen):
                continue
            e = self.chain.projection.events[self.order[p.event]] if p.event in self.order else None
            if e and (
                scene.speaker not in self.present[p.event]
                or p.kind in ("称谓", "言语", "关系", "任职")
            ):
                continue
            past.append(q)
            seen.append(q)
            if e:
                break
        return Passage(address, samples, tuple(past), updates, scope.day, scope.cutoff)


def read(c, store, snapshot, *, receipt=None, day=None):
    from novel.planning.book.materials import specification
    from novel.planning.chapter import results

    chain = continuity.read(c, store, snapshot, receipt=receipt, day=day)
    header = c.execute(
        "SELECT manifest,input_sha256 FROM submissions WHERE book_id=?", (snapshot.book_id,)
    ).fetchone()
    narrator = specification(header)["viewpoint"]
    voices = {}
    for f in chain.frames:
        req = f.request.payload
        row = c.execute(
            "SELECT manifest FROM candidate_handoffs WHERE book_id=? AND writer=? AND chapter=?",
            (snapshot.book_id, req["writer"], f.chapter),
        ).fetchone()
        check(row, "missing_voice_origin")
        manifest = json.loads(row[0])
        check(fingerprint(manifest) == req["candidate"], "changed_voice_origin")
        names = {call.get("viewpoint") for call in manifest["calls"]}
        if len(names) == 1 and None not in names:
            plan = results(c, f.request.expected)
            check(plan.receipt == req["plan"], "wrong_voice_plan")
            scenes = plan.proposal.场次与候选材料编号
            if len(scenes) == 1:
                person = scenes[0].视角.removeprefix("实体")
                if scenes[0].视角.startswith("实体") and person.isdecimal():
                    voices[f.chapter] = (narrator, names.pop(), int(person))
    return Index(snapshot, chain, voices)


def for_task(search, task, scene, *, seam=(), news=()):
    """Resolve the actual planning or P08 grant, never expand it with model arguments."""

    def build(c):
        v = search.view(c, task)
        check(v and v.cutoff == v.snapshot.last_chapter, "outside_scope")
        planner = v.role in ("P03", "P07") and v.allowed is None and not (seam or news)
        check(
            planner
            or v.role == "P08"
            and graph.current(c, search.book, task)["chapter"] == v.cutoff + 1,
            "outside_scope",
        )
        index = read(c, search.store, v.snapshot, day=v.day)
        answer = index.plan(scene) if planner else index.writer(scene, v, seam=seam, news=news)
        check(search.view(c, task) == v, "changed_permission")
        return answer

    return search.db.read(build)
