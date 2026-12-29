"""Ephemeral state from the reader's prefix of the locked ledger, with a separate story clock."""

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from novel.commit.publish.entities import links
from novel.core.material import Citation, Span, Versions
from novel.core.material.model import check, number
from novel.memory import opening, transfer
from novel.memory.opening.model import UNKNOWN, coordinate
from novel.storage.commit import _snapshot
from novel.verify.extract import Located

_CURRENT = ("本场当时", "当时", "此时")


@dataclass(frozen=True, repr=False)
class Party:
    role: str
    name: str
    entity: int | None
    text: str = ""
    path: str = ""
    stance: str = ""


@dataclass(frozen=True, repr=False)
class Event:
    event: int
    chapter: int
    memory: int
    scene_day: int | None
    row: Located
    parties: tuple[Party, ...]

    @property
    def position(self):
        s = self.row.source.spans[-1]
        return self.chapter, s.paragraph, s.end

    @property
    def moment(self):
        t = getattr(self.row.item, "时点", None)
        return self.scene_day if t in _CURRENT else coordinate(t or "", "日")


@dataclass(frozen=True, repr=False)
class Knowledge:
    event: int | None
    moment: int | None
    role: str
    text: str
    path: str
    stance: str
    opening_record: int | None = None
    # Opening predicates can name a different actor from the observer. Keep
    # negation on that predicate, not on the act of hearing it.
    subject: str = UNKNOWN
    speaker: str = UNKNOWN
    negative: str = UNKNOWN


@dataclass(repr=False)
class Projection:
    view: transfer.View
    published: bool = True
    reader: tuple[Citation, ...] = ()
    events: list[Event] = field(default_factory=list)
    pending: list[Event] = field(default_factory=list)
    unresolved: list[Event] = field(default_factory=list)
    resources: dict[tuple, tuple[int, Event]] = field(default_factory=dict)
    qualifications: dict[tuple, Event] = field(default_factory=dict)
    observations: dict[int, list[Knowledge]] = field(default_factory=lambda: defaultdict(list))

    disputes: dict[int, tuple[Event, ...]] = field(default_factory=dict)

    # Indexed by the actual edition and paragraph, never by words alone.
    speech: dict[tuple, list[tuple[Span, frozenset[int]]]] = field(
        default_factory=lambda: defaultdict(list)
    )

    def permits_speech(self, person, quote):
        return all(
            person in audience or span.end <= speech.start or speech.end <= span.start
            for span in quote.spans
            for speech, audience in self.speech.get((quote.source, span.paragraph), ())
        )

    def known(self, entity):
        number(entity, 1)
        return tuple(self.observations.get(entity, ()))


def _participants(c, frame, visible):
    """A later identity link at the same occurrence is not valid at the earlier cutoff."""
    refs, _, expected = links(frame.rows, {})
    actual = c.execute(
        """SELECT p.*,m.event_id origin,m.quote_no,m.spelling label,m.entity_id,m.basis,
                  e.chapter issued,e.proposal
           FROM event_participants p LEFT JOIN chapter_mentions m USING(book_id,chapter,mention_id)
           LEFT JOIN chapter_entities e USING(book_id,entity_id)
           WHERE p.book_id=? AND p.chapter=? ORDER BY p.ordinal""",
        (frame.snapshot.book_id, frame.chapter),
    ).fetchall()
    check(len(actual) == len(expected), "missing_participant")
    proofs = set()
    available = set()
    for r, (n, role, name, spans, text, path, stance) in zip(actual, expected, strict=True):
        check(
            (r["event_id"], r["role"], r["spelling"], r["observation"], r["path"], r["stance"])
            == (n, role, name, text, path, stance)
            and (r["origin"], r["quote_no"], r["label"]) == refs.get(spans, (None, None, None)),
            "changed_participant",
        )
        if identity := r["entity_id"]:
            check(r["issued"] is None or r["issued"] <= frame.chapter, "future_participant")
            key = r["proposal"] if r["issued"] == frame.chapter else f"实体{identity}"
            proof = r["mention_id"], f"事件{n}·{role}·{key}"
            proofs.add(proof)
            if n in visible:
                available.add(proof)
    result = defaultdict(list)
    for r in actual:
        key = r["mention_id"], r["basis"]
        check(not r["entity_id"] or key in proofs, "wrong_participant_identity")
        person = r["entity_id"] if key in available else None
        result[r["event_id"]].append(
            Party(r["role"], r["spelling"], person, r["observation"], r["path"], r["stance"])
        )
    return result


def _detail(out, event, day):
    item = event.row.item
    if item.种类 not in ("资源", "权限", "任职"):
        return
    actor = next((p.entity for p in event.parties if p.role == "主体"), None)
    detail = item.附项
    if not actor:
        out.unresolved.append(event)
        return
    if item.种类 == "资源":
        key = actor, item.对象, detail.批次, detail.保管处, detail.单位
        prior = out.resources.pop(key, None)
        amounts = [s.removesuffix(detail.单位) for s in (item.前态, detail.增减量, item.后态)]
        if not set(key[1:]) & {"待证", UNKNOWN} and all(
            re.fullmatch(r"[+-]?[0-9]{1,18}", s) for s in amounts
        ):
            before, change, after = map(int, amounts)
            if (
                min(before, after) >= 0
                and before + change == after
                and (not prior or prior[0] == before)
            ):
                out.resources[key] = (after, event)
                return
        out.unresolved.append(event)
        return
    office = item.种类 == "任职"
    key = (
        (actor, item.种类, detail.组织, detail.职位)
        if office
        else (actor, item.种类, detail.事项, detail.范围)
    )
    term = detail.任期 if office else detail.起止
    end = coordinate(term, "日")
    out.qualifications.pop(key, None)
    if item.后态 in ("已离任", "离任", "到期", "已到期", "撤销", "已撤销", "失效"):
        return
    if end is not None and day is not None and day > end:
        return
    if (
        item.后态 in ("在任", "已任职", "已获授权", "已授权", "已许可", "有效")
        and not set(key[2:]) & {"待证", UNKNOWN}
        and (office or detail.条件 in ("无", "无条件"))
        and (term in ("永久", "不限") or end is not None and day is not None)
    ):
        out.qualifications[key] = event
    else:
        out.unresolved.append(event)


def perception(event, party, words):
    return heard_words(event.row, party.name, party.text, words)


def _utterance(row, words):
    # A shortened V01 proposition can omit a condition from direct speech.
    direct = [q for q in re.findall(r"[“「‘]([^”」’]+)[”」’]", row.source.quote) if words in q]
    return direct[0] if len(direct) == 1 else words


def heard_words(row, name, text, words):
    """A shortened V01 speech can drop a governing condition or negation.
    Keep a real partial hearing only with evidence for this particular listener.
    """
    if text in ("", "待证", "未明", UNKNOWN) or words.count(text) != 1:
        return False
    evidence = row.source.quote
    if not any(text in q.quote for q in row.citations):
        return False
    words = _utterance(row, words)
    before, _, after = words.partition(text)
    after = after.rstrip("。！？")
    clause = re.split("[。！？；]", before)[-1]
    if not (
        re.search(r"(?:未|不|没|并非|莫|别|无须|勿|从未)[^，,。；！？]{0,8}$", clause)
        or re.search(r"(?:如果|假如|只要|只有|若|除非|倘|才)", clause)
        or re.match(r"[，,]?(?:才|方可|就能)", after)
    ):
        return True
    # Never infer a partial hearing merely because the actor was present.
    cue = re.escape(name) + r"(?:却|也|当时)?只听(?:清|到|见)(?:了)?"
    if re.search(cue + r"[“「‘]" + re.escape(text) + r"[”」’]", evidence):
        return True
    if before and not after and re.search(cue + r"(?:后半句|末尾半句)", evidence):
        return True
    if len(text) > 9:
        return False
    n = "零一二三四五六七八九"[len(text)]
    count = f"(?:{n}|{len(text)}" + ("|两" if len(text) == 2 else "") + ")个?字"
    return not after and bool(re.search(cue + r"(?:最后|末尾|后)" + count, evidence))


def derive(basis, events, *, day=None):
    """Use a per-event formal identity scope with the existing E02 transition rules."""
    view = transfer.View(basis)
    out = Projection(view)
    eligible = []
    for e in events:
        if e.moment is None:
            if day is not None or e.row.item.时点 not in _CURRENT:
                out.unresolved.append(e)
                continue
        elif day is not None and e.moment > day:
            continue
        eligible.append(e)

    dated = any(e.moment is not None for e in eligible)
    for e in sorted(eligible, key=lambda x: (x.moment or 0, x.position, x.event)):
        if dated and e.moment is None:
            out.unresolved.append(e)
            continue
        out.events.append(e)
        names = defaultdict(set)
        for p in e.parties:
            # Unbound duplicate words do not override the role located by both parties.
            if p.role != "提及":
                names[p.name].add(p.entity)
            if p.role in ("感知者", "知情者"):
                missing = ("", "待证", UNKNOWN)
                if (
                    not p.entity
                    or p.text in missing
                    or p.role == "感知者"
                    and e.row.item.种类 == "言语"
                    and not perception(e, p, e.row.item.附项.命题)
                    or p.role == "知情者"
                    and (p.path in missing or p.stance in missing)
                ):
                    if not out.unresolved or out.unresolved[-1] is not e:
                        out.unresolved.append(e)
                    continue
                out.observations[p.entity].append(
                    Knowledge(e.event, e.moment, p.role, p.text, p.path, p.stance)
                )
        aliases = {
            name: (f"实体{next(iter(ids))}",)
            for name, ids in names.items()
            if len(ids) == 1 and None not in ids
        }
        view.basis = replace(basis, aliases=aliases)
        point = (e.chapter, *e.row.key)
        before = len(view.unresolved)
        view.apply(point, e.row, e.moment)
        if len(view.unresolved) > before:
            out.unresolved.append(e)
        _detail(out, e, day)
    view.basis = basis
    return out


def _located(version, quotes, words):
    if not words or words.strip("\r\n") != words:
        return set()
    return {
        hit
        for q in quotes
        for span in q.spans
        for hit in version.locate(span.paragraph, words, within=q).candidates
    }


def _bound_observations(out, pages):
    """An over-wide observation cannot grant another event's private words."""
    by_id = {}
    for event in out.events:
        by_id[event.event] = event
        if event.row.item.种类 != "言语":
            continue
        doc = pages[event.chapter - 1].version
        words = event.row.item.附项.命题
        spoken = _utterance(event.row, words)
        hits = _located(doc, event.row.citations, spoken)
        complete = spoken.rstrip("。！？.!? \t") == words.rstrip("。！？.!? \t")
        audience = frozenset(
            p.entity
            for p in event.parties
            if p.entity
            and (
                p.role == "主体"
                or (
                    complete
                    and p.role == "感知者"
                    and p.text == words
                    and perception(event, p, words)
                )
            )
        )
        for q in hits or event.row.citations:
            for span in q.spans:
                out.speech[q.source, span.paragraph].append((span, audience))
    if not out.speech:
        return
    for person, observations in out.observations.items():
        safe = []
        for k in observations:
            event = by_id[k.event]
            row = event.row
            # Speech fragments have their own reception check in derive().
            if (
                k.role != "感知者"
                or row.item.种类 == "言语"
                or not any(
                    (q.source, s.paragraph) in out.speech for q in row.citations for s in q.spans
                )
            ):
                safe.append(k)
                continue
            doc = pages[event.chapter - 1].version
            hits = _located(doc, row.citations, k.text)
            if len(hits) != 1:
                continue
            quote = hits.pop()
            # A separately heard vocative proves only that exact form of address.
            if out.permits_speech(person, quote) or (
                row.item.种类 == "称谓"
                and k.text == row.item.附项.新称
                and any(
                    p.role == "感知者"
                    and p.entity == person
                    and p.text == k.text
                    and perception(event, p, row.item.附项.新称)
                    for p in event.parties
                )
            ):
                safe.append(k)
            elif row.item.种类 == "行动":
                # Keep a uniquely located result within the actual observation.
                result = row.item.附项.结果
                found = _located(doc, (quote,), result)
                if (
                    result not in ("待证", UNKNOWN, "无")
                    and len(found) == 1
                    and out.permits_speech(person, found.pop())
                ):
                    safe.append(replace(k, text=result))
        out.observations[person] = safe


def _cut(snapshot, frames, cutoff):
    check(
        len(frames) <= snapshot.last_chapter
        and all(
            f.chapter == i
            and f.memory <= snapshot.memory
            and f.snapshot.book_id == snapshot.book_id
            for i, f in enumerate(frames, 1)
        ),
        "wrong_projection",
    )
    if cutoff is None:
        return frames, None
    check(
        type(cutoff) is tuple
        and len(cutoff) == 3
        and all(type(x) is int and x >= 0 for x in cutoff),
        "invalid_cutoff",
    )
    n, p, end = cutoff
    if cutoff == (0, 0, 0):
        return (), None
    check(
        1 <= n <= len(frames) and 1 <= p <= len(frames[n - 1].version.paragraphs), "invalid_cutoff"
    )
    para = frames[n - 1].version.paragraphs[p - 1]
    check(end <= para.end - para.start, "invalid_cutoff")
    complete = p == len(frames[n - 1].version.paragraphs) and end == para.end - para.start
    return frames[:n], None if complete else cutoff


def _seed(c, snapshot, frames, partial):
    if frames:
        return frames[-1].request.expected if partial else frames[-1].snapshot
    if not snapshot.last_chapter:
        return snapshot
    row = c.execute(
        """SELECT s.* FROM memory_publications p JOIN book_snapshots s USING(book_id,snapshot_id)
           WHERE p.book_id=? AND p.commission=? AND p.revision<=? ORDER BY p.revision DESC LIMIT 1""",
        (snapshot.book_id, snapshot.commission, snapshot.memory),
    ).fetchone()
    check(row, "unpublished_memory")
    return Versions(*row)


def project(c, snapshot, frames, *, day=None, cutoff=None):
    if day is not None:
        number(day)
    pages, partial = _cut(snapshot, frames, cutoff)
    seed = _seed(c, snapshot, pages, partial)
    if seed.memory == 0:
        check(
            not pages
            and not seed.last_chapter
            and _snapshot(c, seed.book_id, seed.snapshot_id) == seed,
            "wrong_projection",
        )
        return Projection(
            transfer.View(transfer.Basis(seed.book_id, {}, (), (), ())), published=False
        )
    basis = transfer.initial(c, seed, day=day)
    reader, events, pending, unresolved = [], [], [], []
    for f in pages:
        for p in f.version.paragraphs:
            size = p.end - p.start
            if partial and f.chapter == partial[0]:
                if p.number > partial[1]:
                    break
                if p.number == partial[1]:
                    size = partial[2]
            if size:
                reader.append(f.version.cite((Span(p.number, 0, size),)))
        visible = {
            n
            for n, _, r in f.rows
            if not partial
            or all(
                (f.chapter, q.spans[-1].paragraph, q.spans[-1].end) <= partial
                for q in (*r.citations, *r.requirements, *r.mentions)
            )
        }
        records = [
            (
                group,
                Event(n, f.chapter, f.memory, f.day_at(row.source.spans[-1].paragraph), row, ()),
            )
            for n, group, row in f.rows
            if n in visible
        ]
        proofs = {
            e.event
            for group, e in records
            if group == "change" and (day is None or e.moment is not None and e.moment <= day)
        }
        people = _participants(c, f, proofs)
        for group, e in records:
            target = {"change": events, "doubt": unresolved, "pending": pending}[group]
            target.append(replace(e, parties=tuple(people[e.event])))
    from novel.memory.correction import ledger, overlay

    revisions = tuple(ledger.edits(c, snapshot))
    if frames and len(frames) == snapshot.last_chapter:
        after = sum(n > frames[-1].memory for n, _, _ in revisions)
        check(frames[-1].memory + after == snapshot.memory, "wrong_history_revision")
    events, disputes = overlay.apply(pages, events, revisions, day=day, cutoff=partial)
    if pages:
        origins = tuple(
            (f"实体{n}", ch)
            for n, ch in c.execute(
                """SELECT entity_id,chapter FROM chapter_entities
               WHERE book_id=? AND chapter<=? AND kind='物件' ORDER BY entity_id""",
                (snapshot.book_id, pages[-1].chapter),
            )
        )
        basis = replace(basis, origins=origins)
    out = derive(basis, events, day=day)
    out.disputes = disputes
    _bound_observations(out, pages)
    overlay.mask(out)
    out.reader = tuple(reader)
    out.pending = pending
    out.unresolved.extend(unresolved)
    initial = opening.planning(c, seed)
    records = {r.id: r for r in initial.records}
    for k in reversed(initial.knowledge):
        r = records[k.record_id]
        if k.available(r, seed.last_chapter, day):
            out.observations[k.person].insert(
                0,
                Knowledge(
                    None,
                    k.at_day,
                    "开篇",
                    r.content,
                    r.action,
                    k.stance,
                    r.id,
                    r.name,
                    r.speaker_name,
                    r.negative,
                ),
            )
    return out
