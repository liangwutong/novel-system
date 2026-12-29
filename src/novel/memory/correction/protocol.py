"""N07. Locate V03 decisions against the authorized passages of a locked book."""

import re
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.commit.publish.entities import links
from novel.core.material import Domain, RecordRef, Span
from novel.core.material.model import check
from novel.gateway.approval.document import Citation as Quote
from novel.gateway.schema import StrictModel
from novel.memory.replay.projection import Event, Party
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.verify.extract.evidence import Located, _mentions, uncertainty
from novel.verify.extract.protocol import ChangeItem

from .model import Case, Effect


class Split(StrictModel):
    操作: Literal["拆分"]
    原称: Text


class Later(StrictModel):
    操作: Literal["变化"]


class Correct(StrictModel):
    类型: Literal["更正"]


class Add(StrictModel):
    类型: Literal["补记"]


class Disclose(StrictModel):
    类型: Literal["补叙"]
    披露位置: Quote
    所涉旧事: Text
    原知情者: list[Number]


class Resolve(StrictModel):
    类型: Literal["解除"]
    冲突号: Number
    订正事件: Number


class Record(StrictModel):
    操作: Literal["重提"]
    变化: ChangeItem
    发生日: int = Field(ge=0)
    处置: Annotated[Correct | Add | Disclose | Resolve, Field(discriminator="类型")]


class Retain(StrictModel):
    判定: Literal["原判断有据"]


class Missing(StrictModel):
    判定: Literal["证据不足"]
    待查范围: list[Text] = Field(min_length=1)

    @property
    def 仍未定(self):
        return self.待查范围


class Conflict(StrictModel):
    判定: Literal["定稿冲突"]
    相斥条件: Text
    解除条件: Text


class Amend(StrictModel):
    判定: Literal["需要更正"]
    替代解释: Text
    适用时段: Text
    可见者: list[Number]
    修订: Annotated[Split | Later | Record, Field(discriminator="操作")]


class Answer(StrictModel):
    旧判断: Text
    当时依据: list[Quote]
    新依据: list[Quote]
    已查范围: list[Text]
    解释: Text
    受影响项: list[Text]
    结论: Annotated[Retain | Missing | Conflict | Amend, Field(discriminator="判定")]


def _materials(case):
    check(case.quotes and len(set(case.quotes)) == len(case.quotes), "missing_correction_material")
    for q in case.quotes:
        src = q.source
        src.check_scope(case.snapshot.book_id)
        check(
            len(q.spans) == 1
            and q.quote.strip()
            and len(q.quote) == q.spans[0].end - q.spans[0].start,
            "invalid_correction_range",
        )
        if src.domain == Domain.FINAL:
            check(
                src.local_id <= case.snapshot.last_chapter and src.local_id <= len(case.pages),
                "future_correction",
            )
            case.pages[src.local_id - 1].version.verify(q)
        else:
            check(
                src.domain == Domain.COMMISSION and src.revision == case.snapshot.commission,
                "wrong_correction_source",
            )
    return {f"M{i}": q for i, q in enumerate(case.quotes, 1)}


def blocks(case: Case) -> tuple[Block, ...]:
    d = case.doubt
    ref = RecordRef(
        case.snapshot.book_id, "历史复核", int(case.key[:12], 16) + 1, case.snapshot.memory
    )

    def private(slot, data):
        return Block(slot, canonical(data), ref, scope="private")

    out = [
        private(
            "旧记录或漏项",
            dict(
                类型=d.reason,
                所疑=d.question,
                旧记录=[
                    dict(
                        号=e.event,
                        记录=e.row.item.model_dump(
                            exclude={"引句": True, "附项": {"必要条件依据"}}
                        ),
                        章=e.chapter,
                        段=e.position[1],
                    )
                    for e in case.events
                ],
            ),
        ),
        private(
            "修订",
            dict(
                记忆版=case.snapshot.memory,
                既有冲突号=d.resolves,
                新增材料=case.new_materials,
                要求="已查范围按序列全体M号，证据交材料别号、原段号、唯一逐字引句。受影响项按依赖原样交回。无记录填未记，当时依据留空。"
                "拆分的新依据须含误合原称所在旧句。对照两端时按当时依据、新依据分列。可见者限有据的感知者或知情者实体号。"
                "补记、更正、补叙、解除须重提单项变化，引句也列入新依据。事件当日用本场当时，回叙用第N日，发生日交对应数字，场日不明且原文只说当时则填0。"
                "解除另交既有冲突号及订正事件号，从新增材料引用足以解除相斥条件的原句。仅同日不等于同一时刻，无确证交证据不足。",
            ),
        ),
        private(
            "实体", [dict(事件=e.event, 参与者=[asdict(p) for p in e.parties]) for e in case.events]
        ),
        private(
            "时点", dict(截止章=case.snapshot.last_chapter, 发生日=[e.moment for e in case.events])
        ),
        private("依赖", list(d.affected)),
    ]
    for label, q in _materials(case).items():
        src = q.source
        final = src.domain == Domain.FINAL
        n = q.spans[0].paragraph
        out.append(
            private(
                "相关原段",
                dict(
                    材料别号=label,
                    来源="定稿" if final else "委托",
                    编号=src.local_id,
                    段号=n,
                    本场日=case.pages[src.local_id - 1].day_at(n) if final else None,
                ),
            )
        )
        out.append(
            Block("相关原段", q.quote, q, scope="private", cutoff=src.local_id if final else 0)
        )
    return tuple(out)


def _locate(materials, evidence):
    q = materials.get(evidence.材料别号)
    line = evidence.引句
    check(
        q and q.spans[0].paragraph == evidence.段号 and any(c.isalnum() for c in line),
        "wrong_correction_origin",
    )
    offset = q.quote.find(line)
    check(offset >= 0 and offset == q.quote.rfind(line), "ambiguous_correction_quote")
    start = q.spans[0].start + offset
    return replace(
        q,
        spans=(Span(evidence.段号, start, start + len(line)),),
        quote=line,
        sha256=sha256(line.encode()).hexdigest(),
    )


def _overlap(q, r):
    s = q.spans[0]
    return q.source == r.source and any(
        t.paragraph == s.paragraph and t.start < s.end and s.start < t.end for t in r.spans
    )


def _covers(quotes, e):
    return any(_overlap(q, e.row.source) for q in quotes)


def _entity(e, role):
    ids = {p.entity for p in e.parties if p.role == role}
    check(len(ids) == 1 and None not in ids, "unresolved_correction_entity")
    return ids.pop()


def _state(case, e):
    """Return the exclusive dimension and the confirmed value in that dimension."""
    item = e.row.item
    detail = item.附项
    if item.种类 == "物件" and detail.事项 == "持有" and item.后态 == "已接收":
        return ("物件", _entity(e, "对象")), _entity(e, "接收方")
    if item.种类 == "行动" and detail.动作 == "位置变化" and item.后态 == "已抵达":
        return ("位置", _entity(e, "主体")), _entity(e, "对象")
    if item.种类 == "资源":
        from novel.memory.ledger.evidence import parse

        entry = parse(e, case.pages[e.chapter - 1].version)
        check(not entry.issue and entry.kind == "实存", "unverified_balance")
        return ("实存", entry.account), entry.after
    raise ValueError("not_exclusive_state")


def _pair(case, old, new, conflict):
    check(
        case.doubt.reason in ("变化", "冲突") and len(case.events) == 2, "missing_correction_pair"
    )
    a, b = case.events
    check(a.event != b.event and _covers(old, a) and _covers(new, b), "missing_correction_ends")
    left, x = _state(case, a)
    right, y = _state(case, b)
    check(left == right and x != y and None not in (a.moment, b.moment), "not_competing_values")
    if conflict:
        lo, hi = sorted((a.position, b.position))
        for other in case.history:
            if not (lo < other.position < hi) or other.row.item.种类 != a.row.item.种类:
                continue
            if other.moment != a.moment:
                continue
            try:
                dimension, _ = _state(case, other)
            except ValueError:
                continue
            check(dimension != left, "intermediate_change")
        check(
            a.moment == b.moment
            and re.search("同一刻|同一时刻|同时|同刻|同一瞬", b.row.source.quote),
            "unproved_simultaneity",
        )
        if left[0] == "物件":
            check(
                re.search(
                    "唯一|仅有一|独占|仅此一|同一[件份枚本张]",
                    a.row.source.quote + b.row.source.quote,
                ),
                "unproved_exclusivity",
            )
    else:
        check(a.moment < b.moment, "not_subsequent_change")


def _parties(case, row):
    """Use the same occurrence rule as the locked ledger, including two-stage handoffs."""

    def located(r):
        _, _, entries = links(((1, "change", r),), {})
        for _, role, name, spans, *fields in entries:
            if role != "提及":
                yield (r.source.source, spans, name), Party(role, name, None, *fields)

    bound = {}
    for event in case.events:
        for key, role in located(event.row):
            if key[1]:
                bound.setdefault(key, set()).update(
                    p.entity for p in event.parties if p.entity and replace(p, entity=None) == role
                )
    for key, role in located(row):
        ids = bound.get(key, ())
        yield replace(role, entity=next(iter(ids)) if len(ids) == 1 else None)


def _record(case, materials, change, new, viewers):
    item = change.变化

    def declared(rows):
        quotes = tuple(_locate(materials, q) for q in rows)
        check(
            all(q in new and q.source.domain == Domain.FINAL for q in quotes),
            "missing_change_proof",
        )
        return quotes

    quotes = declared(item.引句)
    origin = quotes[-1]
    check(all(q.source == origin.source for q in quotes), "mixed_change_sources")
    frame = case.pages[origin.source.local_id - 1]
    point = origin.spans[-1]
    day = frame.day_at(point.paragraph)
    row = Located(
        (1, 1),
        item,
        quotes,
        declared(getattr(item.附项, "必要条件依据", ())),
        _mentions(item, frame.version, quotes),
    )
    required = {item.主体}
    if item.种类 == "物件":
        required.update((item.对象, item.附项.接收方, item.附项.交出方))
        if item.后态 == "已接收":
            check(re.search("收下|接过|接收|收到|接下|拿到|取走", origin.quote), "unproved_receipt")
    if item.种类 == "行动" and item.附项.动作 == "位置变化":
        required.add(item.对象)
    check(
        not uncertainty(item, frame.version, point) and required <= {q.quote for q in row.mentions},
        "unproved_correction",
    )
    parties = tuple(_parties(case, row))
    actual = Event(1, frame.chapter, case.snapshot.memory, day, row, parties)
    check(
        actual.moment == (change.发生日 or None)
        and (
            actual.moment is not None
            or day is None
            and item.时点 in ("本场当时", "当时", "此时")
            and not isinstance(change.处置, (Disclose, Resolve))
        ),
        "wrong_occurrence_day",
    )
    if isinstance(change.处置, Disclose):
        check(
            day
            and change.发生日 < day
            and _locate(materials, change.处置.披露位置) == origin
            and item.时点 in origin.quote,
            "unproved_disclosure",
        )
        check(
            set(change.处置.原知情者)
            <= {
                p.entity
                for e in case.events
                if e.moment is not None and e.moment <= actual.moment
                for p in e.parties
                if p.role in ("感知者", "知情者")
            },
            "invented_prior_knower",
        )
    elif not isinstance(change.处置, Resolve):
        check(day == actual.moment, "wrong_change_day")
    known = {
        p.entity
        for p in parties
        if p.role in ("感知者", "知情者")
        and any(
            p in e.parties and set(row.mentions).intersection(e.row.mentions) for e in case.events
        )
    }
    check(set(viewers) <= known, "unproved_correction_viewer")
    return actual


def validate(case: Case, value: Answer) -> Effect:
    materials = _materials(case)
    d = case.doubt
    check(
        value.已查范围 == list(materials)
        and value.受影响项 == list(d.affected)
        and tuple(e.event for e in case.events) == d.events,
        "wrong_correction_scope",
    )
    old = tuple(_locate(materials, q) for q in value.当时依据)
    new = tuple(_locate(materials, q) for q in value.新依据)
    if case.events:
        check(_covers(old, case.events[0]), "missing_old_record")
    else:
        check(not old and value.旧判断 == "未记", "invented_old_record")
    result = value.结论
    base = Effect(result.判定, d.events, tuple(dict.fromkeys((*old, *new))), affects=d.affected)
    if isinstance(result, Missing):
        check(
            any(v.strip() not in ("无", "未说明", "待证") for v in result.待查范围),
            "missing_correction_gap",
        )
        return base
    if isinstance(result, Retain):
        check(
            case.events and all(_covers(base.proof, e) for e in case.events),
            "missing_original_evidence",
        )
        return base
    if isinstance(result, Conflict):
        check(not d.resolves, "existing_correction_conflict")
        _pair(case, old, new, True)
        return base

    op = result.修订.处置 if isinstance(result.修订, Record) else result.修订
    viewers = tuple(result.可见者)
    check(
        new and len(set(viewers)) == len(viewers) and bool(d.resolves) == isinstance(op, Resolve),
        "missing_correction_evidence",
    )
    base = replace(
        base, kind=op.类型 if isinstance(result.修订, Record) else op.操作, viewers=viewers
    )
    if isinstance(op, Later):
        _pair(case, old, new, False)
        check(not viewers, "unexpected_visibility")
        return base
    if isinstance(op, Split):
        check(d.reason == "误认" and len(case.events) == 1 and not viewers, "wrong_split_subject")
        e = case.events[0]
        hits = [q for q in e.row.mentions if q.quote == op.原称]
        ids = {p.entity for p in e.parties if p.name == op.原称 and p.entity}
        check(len(hits) == 1 and len(ids) == 1, "ambiguous_correction_mention")
        first = next((q for q in new if _overlap(q, hits[0]) and op.原称 in q.quote), None)
        check(first, "missing_split_mention")
        return replace(base, name=op.原称, proof=(first, *(q for q in base.proof if q != first)))
    actual = _record(case, materials, result.修订, new, viewers)
    if isinstance(op, (Add, Disclose)):
        # Two mentions of the very same located event must not double the balance.
        item = actual.row.item
        for old_event in case.history:
            old_item = old_event.row.item
            if (old_item.种类, old_item.主体, old_item.对象) == (item.种类, item.主体, item.对象):
                check(
                    not (
                        _covers(actual.row.citations, old_event)
                        and old_item.附项 == item.附项
                        and old_item.后态 == item.后态
                    ),
                    "duplicate_correction",
                )
    if isinstance(op, Resolve):
        check(
            d.resolves == op.冲突号
            and len(d.events) == 2
            and op.订正事件 in d.events
            and all(_covers(base.proof, e) for e in case.events),
            "wrong_resolution",
        )
        target = case.events[d.events.index(op.订正事件)]
        other = next(e for e in case.events if e != target)
        check(_covers(actual.row.citations, target), "unrelated_correction")
        key, y = _state(case, other)
        corrected, x = _state(case, actual)
        check(key == corrected and (x == y or actual.moment != other.moment), "still_conflicting")
        # Fresh proof must concern this change, not an unrelated paragraph tacked onto the reply.
        item = actual.row.item
        label = item.附项.接收方 if item.种类 == "物件" else item.主体
        required = {label, item.对象}
        if actual.moment != target.moment:
            required.add(item.时点)
        check(
            any(
                ref.材料别号 in case.new_materials
                and not any(_covers((q,), e) for e in case.events)
                and all(word in q.quote for word in required)
                for ref, q in zip(value.新依据, new, strict=True)
            ),
            "no_new_resolution_proof",
        )
        base = replace(base, events=(op.订正事件,))
    elif isinstance(op, Correct):
        check(
            len(case.events) == 1 and _covers(actual.row.citations, case.events[0]),
            "unrelated_correction",
        )
    return replace(base, change=actual.row, day=actual.moment, parties=actual.parties)
