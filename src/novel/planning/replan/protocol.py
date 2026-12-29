"""N10. F01 may propose a change, never grant itself a wider remit or change a locked fact."""

from dataclasses import replace
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material import Citation, Domain, RecordRef, Span
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.memory.correction import Doubt
from novel.planning.actions import Action
from novel.planning.actions.terms import compatible_method
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .model import Case


class Quote(StrictModel):
    材料编号: Text
    章号: Number
    段号: Number
    引句: Text


class Range(StrictModel):
    章号: Number
    起段: Number
    止段: Number


class Decision(StrictModel):
    目的: Text
    所守要求: list[Number]
    影响: Text


class Keep(Decision):
    类型: Literal["保留"]


class Wait(Decision):
    类型: Literal["待查"]
    已查: list[Range]
    待查: list[Range]


class Correct(Decision):
    类型: Literal["更正"]
    更正处: Text


class Refer(Decision):
    类型: Literal["复核"]
    复核项: Text


class Replace(Decision):
    类型: Literal["替换"]
    新行动: Action


class Cancel(Decision):
    类型: Literal["撤销"]
    撤销理由: Text


class Stop(Decision):
    类型: Literal["停止"]
    原话: Text
    锁定范围: list[Range] = Field(min_length=1)


class Item(StrictModel):
    待写项: Number
    原版: Number
    前提: list[Text]
    判定: Literal[
        "仍可用", "未到期", "待证", "记忆误读", "前提失效", "定稿冲突", "已锁硬期限无法兑现"
    ]
    章段与引句: list[Quote]
    处置: Annotated[
        Keep | Wait | Correct | Refer | Replace | Cancel | Stop, Field(discriminator="类型")
    ]


class Answer(StrictModel):
    逐项核对: list[Item] = Field(min_length=1)
    下一章能否依原案开始: Literal["是", "否", "待证"]
    理由: Text


def _covers(q, proof):
    s, t = q.spans[0], proof.spans[0]
    return (
        q.source == proof.source
        and q.text_sha256 == proof.text_sha256
        and q.original_sha256 == proof.original_sha256
        and len(proof.spans) == 1
        and s.paragraph == t.paragraph
        and s.start <= t.start < t.end <= s.end
        and q.quote[t.start - s.start : t.end - s.start] == proof.quote
    )


def _materials(case, extra):
    s = case.snapshot
    check(case.initial and all(q in case.reserve for q in extra), "outside_replan_scope")
    pages = {}
    editions = {}
    seen = set()
    for n, q in enumerate((*case.initial, *extra), 1):
        q.source.check_scope(s.book_id, final_evidence=True)
        a = q.spans[0]
        version = q.text_sha256, q.original_sha256
        pos = q.source.local_id, a.paragraph
        check(
            q.source.revision == 1
            and q.source.local_id <= s.last_chapter
            and len(q.spans) == 1
            and a.start == 0
            and a.end == len(q.quote)
            and q.quote.strip()
            and editions.setdefault(q.source.local_id, version) == version
            and pos not in seen,
            "outside_replan_scope",
        )
        seen.add(pos)
        pages[f"M{n}"] = q
    for _, _, _, q in case.mandates:
        q.source.check_scope(s.book_id)
        check(
            q.source.domain == Domain.COMMISSION and q.source.revision == s.commission,
            "stale_replan_mandate",
        )
    ids = {i for i, *_ in case.mandates}
    check(
        case.lines and len(set(line.key for line in case.lines)) == len(case.lines),
        "duplicate_replan_item",
    )
    for line in case.lines:
        check(
            set(line.requirements) <= ids
            and (not line.editable or line.status == "前提失效")
            and all(any(_covers(q, proof) for q in case.initial) for proof in line.proof),
            "unbound_replan_item",
        )
    return pages


def blocks(case: Case, extra=()) -> tuple[Block, ...]:
    pages = _materials(case, extra)
    s = case.snapshot
    ref = RecordRef(s.book_id, "重规划", case.root, s.memory)

    def private(slot, data):
        return Block(slot, canonical(data), ref, "private")

    out = [
        private(
            "已锁版本",
            dict(
                已锁至=s.last_chapter,
                修订=s.memory,
                原案=s.plan,
                委托版=s.commission,
                问题=case.question,
                **({"叙事规模": case.scale} if case.scale else {}),
            ),
        )
    ]
    for label, q in pages.items():
        chapter = q.source.local_id
        out.append(private("原句", dict(材料编号=label, 章号=chapter, 段号=q.spans[0].paragraph)))
        out.append(Block("原句", q.quote, q, "private", cutoff=chapter))
    if not case.mandates:
        out.append(private("委托与期限", []))
    for i, first, last, q in case.mandates:
        out.append(private("委托与期限", dict(要求号=i, 起章=first, 止章=last)))
        out.append(Block("委托与期限", q.quote, q, "private"))
    checklist = []
    for line in case.lines:
        anchors = [
            (label, a.spans[0].start + 1, a.spans[0].end)
            for a in line.proof
            for label, q in pages.items()
            if _covers(q, a)
        ]
        checklist.append(
            dict(
                原版=line.version,
                待写项=line.number,
                前提=line.reasons,
                所守要求=line.requirements,
                最迟核对章=line.deadline,
                相邻依赖=line.neighbors,
                依据位置=anchors,
                已查=line.searched,
                待查=line.missing,
                原行动=line.action.model_dump(),
            )
        )
    out.append(
        private(
            "清单",
            dict(
                逐项=checklist,
                核对方法=(
                    "按清单顺序照录原版、待写项、前提与所守要求。依据位置为材料号及从1起的首末字，逐处用段内唯一引句覆盖。"
                    "未检得可空。已查、待查和锁定范围用章号、起段、止段。仍可用和未到期保留；待证待查，误读和冲突交更正，过期硬承诺停止。"
                    "若发现记忆误读或定稿冲突，必须交更正处及原引，冲突列不重叠的两端。整份暂不改案，不能答是。"
                    "失效项仅可在授权内替换或撤销，其余提交复核。改办法保留简称、已定目标和受众、期限、原依据和可改范围；不得把替代办法当作实绩。"
                ),
            ),
        )
    )
    out.append(
        private(
            "可改项",
            [
                dict(原版=row.version, 待写项=row.number, 可撤销=row.cancelled_allowed)
                for row in case.lines
                if row.editable
            ],
        )
    )
    out.append(private("保留项", [row.key for row in case.lines if not row.editable]))
    return tuple(out)


def _locate(pages, item):
    q = pages.get(item.材料编号)
    check(
        q and (q.source.local_id, q.spans[0].paragraph) == (item.章号, item.段号),
        "wrong_replan_source",
    )
    text = item.引句
    pos = q.quote.find(text)
    check(pos >= 0 and q.quote.rfind(text) == pos, "ambiguous_replan_quote")
    return replace(
        q,
        spans=(Span(item.段号, pos, pos + len(text)),),
        quote=text,
        sha256=sha256(text.encode()).hexdigest(),
    )


def _replacement(line, new):
    old = line.action
    rights = old.可改范围
    check(
        line.editable
        and new.可改范围 == rights
        and compatible_method(rights.保留边界, new.行动.描述)
        and new.行动.简称 == old.行动.简称
        and new.最迟核对处 == old.最迟核对处
        and new.预期结果 == old.预期结果
        and new.执行者
        and (rights.执行者 or new.执行者 == old.执行者)
        and (rights.对象 or new.对象 == old.对象)
        and (rights.办法 or new.行动 == old.行动 and new.前提 == old.前提)
        and (new.行动, new.执行者, new.对象, new.前提) != (old.行动, old.执行者, old.对象, old.前提)
        and new.依据
        and set(old.依据) <= set(new.依据) <= set(old.依据) | {"拟议"}
        and all(new.前提)
        and all(
            "待证" not in group and len(group) == len(set(group))
            for group in (new.执行者, new.对象)
        ),
        "outside_replan_authority",
    )


def _ranges(rows):
    return tuple((r.章号, r.起段, r.止段) for r in rows)


def _decision(case, line, d):
    if line.status in ("仍可用", "未到期"):
        check(isinstance(d, Keep), "keep_plan_required")
    elif line.status == "待证":
        check(
            isinstance(d, Wait)
            and _ranges(d.已查) == line.searched
            and _ranges(d.待查) == line.missing,
            "wrong_replan_gap",
        )
    elif line.status == "前提失效":
        if isinstance(d, Replace):
            _replacement(line, d.新行动)
        elif isinstance(d, Cancel):
            check(line.editable and line.cancelled_allowed, "cancellation_forbidden")
        else:
            check(isinstance(d, Refer), "missing_replan_referral")
    else:
        check(
            isinstance(d, Stop)
            and not line.missing
            and _ranges(d.锁定范围) == line.searched
            and all(1 <= start <= stop for _, start, stop in line.searched)
            and any(
                i in line.requirements
                and q.quote == d.原话
                and 1 <= a <= z <= case.snapshot.last_chapter
                and z - a + 1 == len({n for n, _, _ in line.searched})
                and all(a <= n <= z for n, _, _ in line.searched)
                for i, a, z, q in case.mandates
            ),
            "unconfirmed_locked_deadline",
        )


def _separate(a, b):
    s, t = a.spans[0], b.spans[0]
    return (
        a.source != b.source or s.paragraph != t.paragraph or s.end <= t.start or t.end <= s.start
    )


def validate(case: Case, answer: Answer, extra=()) -> tuple[Citation, ...]:
    pages = _materials(case, extra)
    check(len(case.lines) == len(answer.逐项核对), "missing_replan_item")
    verified = []
    correction = False
    for line, item in zip(case.lines, answer.逐项核对, strict=True):
        check(
            (item.原版, item.待写项) == line.key
            and tuple(item.前提) == line.reasons
            and tuple(item.处置.所守要求) == line.requirements,
            "wrong_replan_item",
        )
        refs = tuple(_locate(pages, e) for e in item.章段与引句)
        check(
            len(set(refs)) == len(refs)
            and all(any(_covers(q, proof) for q in refs) for proof in line.proof)
            and (item.判定 not in ("前提失效", "定稿冲突", "记忆误读") or line.proof),
            "missing_replan_proof",
        )
        if item.判定 in ("记忆误读", "定稿冲突"):
            check(
                isinstance(item.处置, Correct) and line.status != "已锁硬期限无法兑现",
                "correction_required",
            )
            if item.判定 == "定稿冲突":
                check(any(_separate(a, b) for a in refs for b in refs), "missing_conflict_sources")
            correction = True
        else:
            check(item.判定 == line.status, "wrong_replan_item")
            _decision(case, line, item.处置)
        verified.extend(refs)
    if correction:
        check(
            answer.下一章能否依原案开始 != "是"
            and all(not isinstance(r.处置, (Replace, Cancel)) for r in answer.逐项核对),
            "correction_first",
        )
    return tuple(verified)


def referrals(case: Case, answer: Answer, extra=()) -> tuple[Doubt, ...]:
    """Only project event identities verified by the ledger. Missing links stay pending."""
    verified = iter(validate(case, answer, extra))
    out = []
    for line, item in zip(case.lines, answer.逐项核对, strict=True):
        refs = tuple(next(verified) for _ in item.章段与引句)
        if not isinstance(item.处置, Correct):
            continue
        conflict = item.判定 == "定稿冲突"
        ids = tuple(dict.fromkeys(line.event_ids))
        if (
            len(line.event_ids) != len(line.proof)
            or len(ids) != (2 if conflict else 1)
            or any(i <= 0 for i in ids)
        ):
            continue
        positions = {(q.source.local_id, q.spans[0].paragraph) for q in refs}
        spans = tuple((ch, p, p) for ch, p in sorted(positions))
        if conflict:
            by_event = {n: set() for n in ids}
            for n, proof in zip(line.event_ids, line.proof, strict=True):
                by_event[n].update(q for q in refs if _covers(q, proof))
            left, right = by_event.values()
            if not any(_separate(a, b) for a in left for b in right):
                continue
            # N07 requires both events and the entire intervening text. We cannot assume
            # the last supplied paragraph of a chapter was actually its final paragraph.
            ch, first = min(positions)
            end, last = max(positions)
            if ch != end:
                continue
            available = {
                q.spans[0].paragraph
                for q in (*case.initial, *extra)
                if q.source.local_id == ch and first <= q.spans[0].paragraph <= last
            }
            if len(available) != last - first + 1:
                continue
            spans = ((ch, first, last),)
        out.append(
            Doubt(
                "冲突" if conflict else "误认",
                item.处置.更正处,
                ids,
                spans,
                (f"版本{line.version}行动{line.number}",),
            )
        )
    return tuple(out)
