"""Compare a proposed change to adopted P07, P02 and the matching source check."""

import json
import re

from novel.memory.transfer import UNPROVED_PERMISSION


def _approved(c, snapshot, plan, doc):
    from novel.planning import chapter
    from novel.planning.book.materials import digest

    if not (
        doc.manifest.get("plan")
        and getattr(plan, "receipt", None) == doc.manifest["plan"]
        and getattr(plan, "version", None)
    ):
        return False
    actual = chapter.results(c, snapshot)
    if (
        actual.receipt != plan.receipt
        or actual.version != plan.version
        or actual.review != plan.review
        or doc.parent != actual.task
        or doc.branch != actual.branch
    ):
        return False
    saved = c.execute(
        "SELECT comparison FROM chapter_plan_adoptions WHERE book_id=? AND version=?",
        (snapshot.book_id, plan.version),
    ).fetchone()
    comparison = json.loads(saved[0])
    return bool(
        comparison["checked"] and comparison["approval"]["checked"] == digest(comparison["checked"])
    )


def _planned(plan, row):
    x = row.item
    d = x.附项
    words = [x.主体, x.对象]
    if x.种类 == "规则":
        words.extend((d.适用方, d.地点, d.行为, d.效果, d.条件, d.例外, d.起止, d.代价, d.覆盖关系))
    elif x.种类 == "权限":
        words.extend((d.授予方, d.事项, d.范围, d.起止, d.条件, d.转授限制))
    else:
        words.extend((d.地点, d.动作, d.结果))
    if x.时点 not in ("本场当时", "当时", "此时"):
        words.append(x.时点)
    if any(w in ("未说明", "待证") for w in words):
        return False
    text = "".join(q.quote for q in row.citations)
    required = {w for w in words if w not in ("无", "无条件", "永久")}
    negate = re.compile(
        "传闻|据说|听说|(?:不|未|没|没有|禁止)(?:允许|授权|同意|准许|承认|生效|处置)"
    )
    if negate.search(text) or not all(w in text for w in required):
        return False
    return any(
        v.类别 == "行动"
        and v.判定 == "成立"
        and not negate.search(v.原句)
        and all(w in v.原句 for w in required)
        for v in plan.review.核对项
    )


def review(c, store, snapshot, plan, aggregate, view, *, groups=()):
    """Only the current candidate may be repaired. Return keys needing a fresh P07 decision."""
    from . import ENDED, read

    doc = aggregate.candidate
    approved = None
    held = []
    prior = {}
    for row in aggregate.changes:
        x = row.item
        if x.种类 not in ("权限", "规则") and not (x.种类 == "行动" and x.后态 == "已行使"):
            continue
        if approved is None:
            approved = _approved(c, snapshot, plan, doc)
        if approved and _planned(plan, row):
            from novel.memory.replay.projection import Event

            p = row.source.spans[-1].paragraph
            moment = next(
                (g.moment for g in groups if g.first <= p <= g.last),
                doc.manifest["calls"][0]["moment"],
            )
            day = Event(0, doc.chapter, 0, moment or None, row, ()).moment
            if day is not None:
                if x.种类 == "规则":
                    continue
                if day not in prior:
                    prior[day] = read(c, store, snapshot, day=day)
                a = prior[day]
                d = x.附项
                if x.种类 == "权限":
                    if x.后态 in ENDED:
                        if a.can_revoke(x):
                            continue
                    elif a.can_grant(d.授予方, d.事项, x.对象, d.范围):
                        continue
                elif a.can_use(x.主体, d.动作, x.对象, d.地点):
                    continue
        error = ((doc.chapter, *row.key), UNPROVED_PERMISSION)
        if error not in view.unresolved:
            view.unresolved.append(error)
        held.append(row.key)
    return tuple(held)
