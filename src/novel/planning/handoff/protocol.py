"""F02 may describe consequences. Only actual outcomes can establish handoff facts."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.memory.correction import Doubt


class Edition(StrictModel):
    章号: Number
    定稿号: Number
    收据: Text


class Scope(StrictModel):
    卷号: Number
    记忆修订: Number
    章序: list[Edition]


class Quote(StrictModel):
    章号: Number
    段号: Number
    原句: Text


class Evidence(Quote):
    事件号: Number


class Claim(StrictModel):
    判断: Text
    依据: list[Evidence] = Field(min_length=1)


class Goal(StrictModel):
    目标号: Number
    判断: Literal["尚未写明", "有进展", "已达成"]
    依据: list[Evidence]


class Known(Claim):
    人物: Number
    途径: Literal["亲历", "转听", "猜测"]


class Promise(StrictModel):
    承诺: Evidence
    履行: list[Evidence] = Field(description="无实证时交空表。不得将承诺自身、意向或传闻当作履行。")


class Categories(StrictModel):
    用户待兑现项: list[Number]
    人物承诺: list[Promise]
    可暂搁支线: list[Claim]
    规划私有设想: list[Text]


class Query(StrictModel):
    疑点: Text
    依据: Evidence
    原因: Literal["误认", "待查"]


class Answer(StrictModel):
    覆盖卷章与版本: Scope
    目标对照: list[Goal]
    末场承接: Quote
    人物选择及后果: list[Claim]
    关系与物件: list[Claim]
    人物各自所知: list[Known]
    读者已知: list[Claim]
    未完行动与期限: list[Claim]
    长线: list[Claim]
    四类交接: Categories
    先核条件: list[Claim]
    待核实: list[Query]


@dataclass(frozen=True, repr=False)
class Checked:
    answer: Answer
    quotes: tuple
    referrals: tuple
    ids: frozenset

    @property
    def ready(self):
        return not self.answer.待核实


def coverage(unit):
    return Scope(
        卷号=unit.doc.volume,
        记忆修订=unit.revision,
        章序=[
            Edition(章号=f.chapter, 定稿号=f.version.text.source.revision, 收据=f.receipt)
            for f in unit.frames
        ],
    )


def validate(unit, value):
    check(value.覆盖卷章与版本 == coverage(unit), "wrong_handoff_coverage")
    tail = unit.tail
    check(
        value.末场承接
        == Quote(章号=tail.source.local_id, 段号=tail.spans[0].paragraph, 原句=tail.quote),
        "wrong_handoff_tail",
    )
    items = value.四类交接
    check(items.用户待兑现项 == list(unit.doc.required), "wrong_outstanding_requirements")
    check(set(items.规划私有设想) <= set(unit.doc.private), "unissued_assumption")
    events = {e.event: e for e in unit.events}
    references = {}

    def actual(row, *, doubt=False):
        event = events.get(row.事件号)
        check(
            event
            and event.chapter == row.章号
            and (doubt or event.event not in unit.doc.uncertain),
            "unknown_handoff_event",
        )
        hits = [
            q
            for q in event.row.citations
            if q.spans[0].paragraph == row.段号 and q.quote == row.原句
        ]
        check(len(hits) == 1, "wrong_handoff_evidence")
        references[event.event, hits[0].spans] = hits[0]
        return event

    goals = unit.doc.goals["预期"]["阶段结果"]
    check(
        [x.目标号 for x in value.目标对照] == list(range(1, len(goals) + 1)), "unmatched_forecast"
    )
    for x in value.目标对照:
        check(bool(x.依据) == (x.判断 != "尚未写明"), "unproved_goal")
        for item in x.依据:
            e = actual(item)
            check(
                e.event not in unit.doc.pending
                and (x.判断 != "已达成" or e.row.item.种类 not in ("约定", "言语")),
                "unproved_goal",
            )
    for claim in (
        *value.人物选择及后果,
        *value.关系与物件,
        *value.人物各自所知,
        *value.读者已知,
        *value.未完行动与期限,
        *value.长线,
        *items.可暂搁支线,
        *value.先核条件,
    ):
        for row in claim.依据:
            e = actual(row)
            check(
                e.event not in unit.doc.pending or claim in value.未完行动与期限,
                "unfinished_handoff_event",
            )
            if isinstance(claim, Known):
                check((e.event, claim.人物, claim.途径) in unit.doc.known, "wrong_listener")
    promises = {
        e.event
        for e in unit.events
        if e.event not in unit.doc.uncertain
        and getattr(e.row.item, "种类", None) == "约定"
        and e.row.item.附项.性质 in ("承诺", "约定")
    }
    for item in items.人物承诺:
        origin = actual(item.承诺)
        check(origin.event in promises, "unknown_promise")
        promises.remove(origin.event)
        actors = {p.entity for p in origin.parties if p.role == "主体" and p.entity}
        for result in item.履行:
            e = actual(result)
            check(
                e.position > origin.position
                and getattr(e.row.item, "种类", None) in ("行动", "物件")
                and (e.row.item.种类 != "物件" or e.row.item.后态 == "已接收")
                and (origin.moment is None or e.moment is not None and e.moment >= origin.moment)
                and e.row.item.对象 == origin.row.item.对象
                and e.row.item.后态 not in ("未完成", "未发生", "准备", "在途", "待证", "未说明")
                and any(p.entity in actors and p.role in ("主体", "交出方") for p in e.parties),
                "unsupported_fulfilment",
            )
    check(not promises, "missing_promise")
    referrals = []
    for item in value.待核实:
        e = actual(item.依据, doubt=True)
        if item.原因 == "误认":
            first = min(q.spans[0].paragraph for q in e.row.citations)
            last = max(q.spans[-1].paragraph for q in e.row.citations)
            referrals.append(Doubt("误认", item.疑点, (e.event,), ((e.chapter, first, last),)))
    ids = frozenset(n for n, _ in references)
    check(
        not any(e.event not in ids for e in unit.events if e.event in unit.doc.pending),
        "missing_open_event",
    )
    if unit.groups:
        check(ids == frozenset(n for g in unit.groups for n in g.ids), "lost_group_evidence")
    return Checked(value, (tail, *references.values()), tuple(referrals), ids)
