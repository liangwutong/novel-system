"""F04. Bind each claimed result to the reader's text and the same provisional events."""

import re

from novel.core.material.model import check
from novel.memory.opening.model import coordinate
from novel.verify.review.judgment import _inside, _ordered, _quotes

from .protocol import CASES, Breach, Finding, Lookup, Replan, Revision, Submit


def _delivery(packet, requirement, act, records):
    # V01 may have paired an earlier handoff with a later receipt. Both must be read.
    n = requirement.id
    duty = packet.obligations[n]
    credits = [c for c in packet.credits if c.duty == n]
    check(
        packet.balances.get(n) == 0
        and sum(c.amount for c in credits) == duty.quantity
        and act.执行者 == [duty.giver]
        and act.对象 == duty.asset
        and act.接收者 == [duty.recipient],
        "missing_delivery",
    )
    expected = tuple(event for c in credits for event in c.events)
    check(records and records == expected, "wrong_delivery")
    for credit in credits:
        event = credit.events[-1]
        check(
            credit.point == (packet.permit.chapter, *event.key)
            and event.item.后态 == "已接收"
            and act.动作 in event.source.quote,
            "unconfirmed_receipt",
        )


def _participants(packet, act, records, result, prior=None):
    """Without an E02 duty, still tie named parties to the cited event, not another action."""

    delivery = result.动作 in ("交给", "交付", "交出", "归还")
    aliases = prior.names if prior else packet.basis.aliases
    names = {name: set(ids) for name, ids in aliases.items()}
    if not delivery and not prior:
        # A D06 identity need not have acted in the opening. Only use its name, never its intent.
        for r in packet.plan.graph.memory.records:
            if (
                r.subject
                and r.state in ("已核", "待办", "生效")
                and r.name not in ("待证", "未说明")
            ):
                names.setdefault(r.name, set()).add(f"实体{r.subject}")
    parties = {*act.执行者, act.对象, *act.接收者} - {"无"}
    for key in parties:
        if not prior and key.startswith("拟议"):
            names.setdefault(key.partition(":")[2], set()).add(key)

    events = [r.item for r in records if act.动作 in r.source.quote]
    if delivery:
        check(
            any(
                e.种类 == "物件"
                and e.后态 == "已接收"
                and names.get(e.对象) == {act.对象}
                and len(act.执行者) == len(act.接收者) == 1
                and names.get(e.附项.交出方) == set(act.执行者)
                and names.get(e.附项.接收方) == set(act.接收者)
                for e in events
            ),
            "missing_delivery",
        )
    elif moves := [e for e in events if e.种类 == "行动"]:
        for actor in act.执行者:
            check(
                any(
                    names.get(e.主体) == {actor}
                    and (act.对象 == "无" or names.get(e.对象) == {act.对象})
                    for e in moves
                ),
                "unknown_participant",
            )
    for key in parties:
        labels = [name for name, ids in names.items() if ids == {key}]
        check(
            any(name in c.quote for r in records for c in r.citations for name in labels),
            "unknown_participant",
        )


def _action(packet, requirement, act, quotes, complete, result):
    check(_ordered(act.证句号, range(1, len(quotes) + 1)), "missing_support")
    proof = [quotes[i - 1] for i in act.证句号]
    check(any(act.动作 in q.quote for q in proof), "unquoted_action")
    ids = act.变化序号
    prior = getattr(requirement, "prior", None)
    if prior:
        check(not ids and complete, "wrong_prior_change")
        # A historical citation can never refer to a similarly numbered current change.
        records = tuple(r for r in prior.rows if all(q in proof for q in r.citations))
        check(records, "missing_prior_change")
    else:
        if not ids:
            check(not complete, "missing_changes")
            return
        check(_ordered(ids, packet.changes), "unknown_change")
        records = tuple(packet.changes[i] for i in ids)
        evidence = [s for q in proof for s in q.spans]
        for row in records:
            for q in row.citations:
                packet.aggregate.candidate.version.verify(q)
                check(all(_inside(part, evidence) for part in q.spans), "incomplete_action")
    if not complete:
        return
    check(
        act.成立方式 in ("实际完成", "本人实际完成")
        and act.时点 == records[-1].item.时点
        and act.时点 not in ("未说明", "待证")
        and any(act.动作 in row.source.quote for row in records),
        "unproved_action",
    )
    if requirement and requirement.record.day is not None:
        # A relative time belongs to the result paragraph, never the first or latest scene.
        end = records[-1].source
        day = coordinate(act.时点, "日")
        if act.时点 in ("本场当时", "当时", "此时"):
            day = (
                prior.days[prior.rows.index(records[-1])]
                if prior
                else packet.moments.get(end.spans[-1].paragraph, packet.moment) or None
            )
        check(day == requirement.record.day and act.动作 in end.quote, "wrong_terminal_time")
    if requirement and any(
        word in packet.origins[k].quote
        for k in requirement.quotes
        for word in ("亲手", "亲自", "本人")
    ):
        check(act.成立方式 == "本人实际完成", "wrong_performer")
        # A named handoff by proxy contradicts a personal handoff even if V01 copied the giver.
        for record in records:
            e = record.item
            if e.种类 == "物件":
                proxy = r"[代替]" + re.escape(e.附项.交出方) + r"(?:转交|交付|交给|归还)"
                check(
                    not any(re.search(proxy, q.quote) for q in record.citations), "proxy_delivery"
                )
    if not prior and requirement and requirement.id in packet.obligations:
        _delivery(packet, requirement, act, records)
    else:
        _participants(packet, act, records, result, prior)


def _finding(packet, row, scope, missing, requirement=None):
    doc = packet.aggregate.candidate
    prior = getattr(requirement, "prior", None)
    if requirement:
        window = row.指定结果及期限
        check(
            window.委托 == list(requirement.quotes)
            and (window.起章, window.止章) == requirement.window
            and window.起章 <= (prior.chapter if prior else doc.chapter) <= window.止章,
            "wrong_requirement",
        )
        pairs = dict(zip(requirement.keys, requirement.actions, strict=True))
    else:
        pairs = {row.责任号: packet.own[row.责任号]}
    if prior:
        check(row.仍缺哪一步 == "无" and prior.chapter < doc.chapter, "wrong_prior_scope")
        quotes = tuple(packet.origins[k] for k in prior.labels)
        check(
            [(q.章号, q.材料别号, q.段号, q.引句) for q in row.支撑章段与引句]
            == [
                (prior.chapter, k, q.spans[0].paragraph, q.quote)
                for k, q in zip(prior.labels, quotes, strict=True)
            ],
            "wrong_prior_quote",
        )
    else:
        check(all(q.章号 == doc.chapter for q in row.支撑章段与引句), "wrong_chapter")
        quotes = _quotes(packet, row.支撑章段与引句, scope)
    if not quotes:
        check(missing and not row.谁做了什么, "missing_terminal_quote")
        return
    expected = [
        (key, a.执行者, obj, r.受众) for key, (a, r) in pairs.items() for obj in r.对象 or ["无"]
    ]
    if row.仍缺哪一步 == "无":
        actual = [(a.责任号, a.执行者, a.对象, a.接收者) for a in row.谁做了什么]
        check(
            actual == expected
            and (expected or (requirement and requirement.record.kind == "禁令")),
            "wrong_parties",
        )
        if expected:
            check(row.产生什么后果 not in ("无", "待证", "未说明"), "missing_consequence")
    for act in row.谁做了什么:
        check(act.责任号 in pairs, "wrong_duty")
        _action(packet, requirement, act, quotes, row.仍缺哪一步 == "无", pairs[act.责任号][1])


def assess(packet, value):
    """Return a verified disposition only. The caller owns all authorization and mutation."""
    check(type(value) in CASES, "invalid_terminal")
    doc = packet.aggregate.candidate
    doc.version.text.verify(doc.text.encode())
    check(
        doc.chapter == packet.permit.chapter
        and (packet.requirements or packet.own)
        and [v.责任号 for v in value.自拟结果] == list(packet.own)
        and [v.要求号 for v in value.逐项] == list(packet.requirements)
        and set(packet.permit.requirements) <= packet.requirements.keys(),
        "incomplete_terminal",
    )
    unresolved = [v.要求号 for v in value.逐项 if v.仍缺哪一步 != "无"]
    own = [v.责任号 for v in value.自拟结果 if v.仍缺哪一步 != "无"]
    submit = isinstance(value, Submit)
    check(submit == (not unresolved and not own) == (value.处置 == "无"), "wrong_disposition")
    if isinstance(value, Breach):
        # A missing or expired prior duty blocks material assembly; F04 cannot declare a new breach.
        raise ValueError("no_locked_deadline")
    if isinstance(value, Lookup):
        check(_ordered(value.待核范围, packet.coverage), "wrong_lookup")
    if isinstance(value, Revision):
        ids = value.最小范围
        check(
            _ordered(ids, packet.coverage)
            and ids[-1] - ids[0] + 1 == len(ids)
            and value.通过条件 != "无",
            "wrong_repair_range",
        )
    if isinstance(value, Replan):
        check(
            value.前置行动 not in ("无", value.后续责任)
            and (
                value.后续责任 in own
                or any(value.后续责任 in packet.requirements[n].keys for n in unresolved)
            ),
            "wrong_sequence",
        )
    for row in [*value.逐项, *value.自拟结果]:
        pending = row.仍缺哪一步 != "无"
        scope = value.最小范围 if pending and isinstance(value, Revision) else packet.coverage
        _finding(
            packet,
            row,
            scope,
            pending and isinstance(value, Lookup),
            packet.requirements[row.要求号] if isinstance(row, Finding) else None,
        )
    return {Submit: "passed", Lookup: "evidence", Revision: "revision", Replan: "replan"}[
        type(value)
    ]


def correction(packet, value):
    check(assess(packet, value) == "revision", "not_terminal_repair")
    return tuple(value.最小范围), tuple(
        f"委托{x.要求号}" if isinstance(x, Finding) else x.责任号
        for x in [*value.逐项, *value.自拟结果]
        if x.仍缺哪一步 != "无"
    )
