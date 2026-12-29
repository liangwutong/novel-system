"""N09. Match a consumer's necessary result against effective, signed occurrences only."""

import re
from dataclasses import dataclass

from novel.book.verify.lengths import _exact
from novel.core.material import Domain
from novel.memory.continuity import Continuity
from novel.memory.replay.projection import Event
from novel.planning.actions.evidence import at_site, identified, present, proxy, witnessed
from novel.planning.actions.protocol import Action, Result
from novel.planning.actions.terms import boundary, personal, visual

_HANDOFF = {"交给", "交付", "交出", "归还", "移交", "接收"}
_UNSPECIFIED = {"无", "不限", "无额外条件"}
_DIGITS = "[零〇一二三四五六七八九十百千万亿两0-9]+"
_PERSONAL = {"亲历", "本人执行", "亲手", "亲手交付", "本人交付", "亲自交付"}
_WITNESS = {"在场见证", "见证", "本人见证", "亲眼见证"}
_CURRENT = {"仍持有", "持有", "持有状态未变", "接收方仍持有"}


@dataclass(frozen=True, slots=True)
class Match:
    status: str
    evidence: tuple[int, ...]
    reasons: tuple[str, ...]
    remaining: str = ""


def _ids(refs, identities):
    people = set()
    for name in refs:
        code = re.fullmatch(r"实体([1-9][0-9]{0,18})", name)
        n = int(code[1]) if code else identities.get(name) if name.startswith("拟议") else None
        if type(n) is not int or n < 1:
            return None
        people.add(n)
    return people if len(people) == len(refs) else None


def _role(e, role):
    ids = {p.entity for p in e.parties if p.role == role}
    return next(iter(ids)) if len(ids) == 1 else None


def _observed(e):
    item = e.row.item
    seen = set()
    for p in e.parties:
        if p.role != "感知者" or not p.entity or not p.text:
            continue
        text = e.row.source.quote
        if text.count(p.text) != 1 or p.name not in text or re.search("听说|传言|没|未|否认", text):
            continue
        if item.种类 == "物件":
            actual = (
                item.对象 in p.text
                and item.附项.接收方 in p.text
                and re.search("收下|收到|接收|接过", p.text)
            )
        else:
            actual = item.种类 == "行动" and item.附项.结果 in p.text
        if actual:
            seen.add(p.entity)
    return seen


def _amount(standard, item, unit):
    """Require the entire test to describe this receipt, not a later dependent action."""
    who = re.escape(item.附项.接收方)
    what = re.escape(item.对象)
    phrase = rf"(?:{who})?已?(?:收到|收下|接过|接收)(?:了)?"
    m = re.fullmatch(
        rf"{phrase}(?:({_DIGITS}){re.escape(unit)})?{what}(?:({_DIGITS})次)?[。]?",
        standard,
    )
    if not m:
        return (1, "次") if standard in ("已接收", "已收到", "完成交接") else None
    if m[1] and m[2]:
        return None
    n = _exact(m[1] or m[2] or "1")
    return (n, unit if m[1] else "次") if n else None


def _handoff(chain, e, result, asset, recipient):
    item = e.row.item
    if item.种类 != "物件" or item.后态 != "已接收" or item.附项.事项 != "持有":
        return None
    if not at_site(item, result):
        return None
    if _role(e, "接收方") != recipient or not _role(e, "交出方"):
        return None
    point = (e.chapter, *e.row.key)
    # E02 has already paired any dispatch with its receipt and checked the asset's edition.
    key = f"实体{asset}"
    periods = [
        p
        for p in chain.view.periods
        if p.asset == key
        and p.right == "持有"
        and p.party == f"实体{recipient}"
        and p.start == point
    ]
    if len(periods) != 1:
        return None
    target = _amount(result.完成标准, item, chain.view.assets[key].unit)
    if target:
        n, unit = target
        return n, unit, 1 if unit == "次" else periods[0].quantity


def possession(chain, asset, recipient, quantity, evidence):
    try:
        chain.holding(asset, recipient)
    except ValueError:
        # Only an independently confirmed transfer out can contradict current possession.
        for e in reversed(chain.projection.events):
            if _role(e, "对象") != asset or _role(e, "交出方") != recipient:
                continue
            other = _role(e, "接收方")
            if not other or chain.view.amount(f"实体{asset}", "持有", f"实体{recipient}"):
                break
            try:
                if chain.holding(asset, other) == e:
                    return Match("失效", (*evidence, e.event), ("后续交接已改变持有者",))
            except ValueError:
                pass
        return Match("待证", evidence, ("当前持有未确证",))
    if chain.view.amount(f"实体{asset}", "持有", f"实体{recipient}") < quantity:
        return Match("待证", evidence, ("现持数量不足",))


def _versions(chain):
    return {i: f.version for i, f in enumerate(chain.frames, 1)}


def _stock(chain, events, result, actors, objects):
    from novel.memory import ledger

    for e in events:
        x = e.row.item
        if (
            x.种类 != "资源"
            or actors != {_role(e, "主体")}
            or objects != {_role(e, "对象")}
            or x.附项.保管处 != result.场合
        ):
            continue
        d = x.附项
        size = re.fullmatch(
            re.escape(d.批次 + x.对象 + result.动作) + f"({_DIGITS})" + re.escape(d.单位),
            result.完成标准,
        )
        if not size or not (wanted := _exact(size[1])):
            continue
        book = ledger.replay(chain.projection, _versions(chain), day=chain.day)
        account = ledger.Account(_role(e, "主体"), x.对象, d.批次, d.保管处, d.单位)
        balance = book.balance(account)
        ids = tuple(p.event for p in balance.entries)
        n = balance.available if result.动作 == "可用" else balance.actual
        if e.event not in ids or balance.issues or n is None:
            return Match("待证", ids, ("实存明细待核",))
        if n < wanted:
            return Match("部分", ids, ("同批数量不足",), f"{wanted - n}{d.单位}")
        return Match("满足", ids, ())
    return Match("待证", (), ("账户、批次或单位未落实",))


def _extra(chain, condition, who, result, objects, live, used):
    """Re-evaluate knowledge, truth or permission on this cut, never on the old plan."""
    from novel.memory.authority import Authority, Need
    from novel.memory.knowledge import Trace

    if condition == "事实成立" or condition in ("已知", "知情", "已获知") and who and len(who) == 1:
        trace = Trace(chain.projection, _versions(chain))
        words = result.完成标准
        finding = (
            trace.fact(words, day=chain.day)
            if condition == "事实成立"
            else trace.received(next(iter(who)), words, day=chain.day)
        )
        if finding.evidence and objects == {_role(live[i], "对象") for i in finding.evidence}:
            refs = tuple(dict.fromkeys([*used, *finding.evidence]))
            if finding.status == "确立命题":
                return Match("满足", refs, ())
            if finding.status == "明确否定":
                return Match("失效", refs, ("后续确证已否定原命题",))
    if (
        condition == "仍有权限"
        and who
        and len(who) == 1
        and chain.day is not None
        and len(objects) == 1
    ):
        need = Need(next(iter(who)), live[used[0]].row.item.对象, result.动作, result.场合)
        d = Authority(chain.projection, chain.day).decide(need)
        refs = tuple(dict.fromkeys([*used, *d.events]))
        return Match("满足", refs, ()) if d.allowed else Match("待证", refs, (d.reason,))
    return Match("待证", tuple(used), ("附加条件没有独立实证",))


def compare(
    chain: Continuity,
    action: Action,
    result: Result,
    condition: str,
    events: tuple[Event, ...],
    *,
    identities=None,
) -> Match:
    """No reachability, deadlines or search decisions here. Absence never implies a breach."""
    identities = identities or {}
    actors = _ids(action.执行者, identities)
    audience = _ids(result.受众, identities)
    # Inherit only a missing field, never an explicit but unresolved target.
    objects = _ids(result.对象 or action.对象, identities)
    delivery = result.动作 in _HANDOFF
    fixed = delivery and (not action.可改范围.执行者 or personal(boundary(action)))
    if not objects or audience is None or delivery and len(audience) != 1:
        return Match("待证", (), ("对象或接收方身份未核定",))
    condition = condition.strip().removeprefix("须")
    recipient = next(iter(audience)) if delivery else None
    who = actors
    if m := re.fullmatch("实体([1-9][0-9]{0,18})(.+)", condition):
        who, condition = {int(m[1])}, m[2]
        if condition in _UNSPECIFIED or condition in _CURRENT and who != {recipient}:
            return Match("待证", (), ("指定主体与必要前提不符",))
    live = {e.event: e for e in chain.projection.events}
    rows = {
        e.event: e
        for e in events
        if live.get(e.event) == e and e.row.source.source.domain is Domain.FINAL
    }
    if result.动作 in ("实存", "可用") and condition in _UNSPECIFIED and not audience:
        return _stock(chain, rows.values(), result, actors, objects)
    missing = []
    used = []
    for asset in sorted(objects):
        total = 0
        target = None
        for e in rows.values():
            if _role(e, "对象") != asset or not present(e.row, boundary(action)):
                continue
            item = e.row.item
            if delivery:
                found = _handoff(chain, e, result, asset, recipient)
                if not found:
                    continue
                n, unit, amount = found
                actor = recipient if result.动作 == "接收" else _role(e, "交出方")
                # A weaker consumer condition cannot waive the original performer.
                if fixed and (actors != {actor} or proxy(e.row)):
                    continue
            else:
                actor = _role(e, "知情者" if item.种类 == "知情" else "主体")
                if not identified(item, result) or actors != {actor}:
                    continue
                listeners = {p.entity for p in e.parties if p.role == "听者" and p.entity}
                if visual(boundary(action)):
                    seen = {
                        p.entity
                        for p in e.parties
                        if p.role == "感知者"
                        and p.entity
                        and witnessed(e.row, p.name, p.text, sight=True)
                    }
                    if not audience <= seen:
                        continue
                else:
                    seen = _observed(e)
                if not audience <= (listeners if item.种类 == "言语" else seen):
                    continue
                n, unit, amount = 1, "次", 1
            if condition in _PERSONAL and (who != {actor} or proxy(e.row)):
                continue
            if condition in _WITNESS and (not who or not who <= _observed(e)):
                continue
            if target and target != (n, unit):
                return Match("待证", tuple(used), ("计量口径不一",))
            target = n, unit
            total += amount
            used.append(e.event)
        if not target:
            missing.append(f"实体{asset}待证")
        elif total < target[0]:
            missing.append(f"{target[0] - total}{target[1]}")
        elif delivery and condition in _CURRENT:
            verdict = possession(
                chain, asset, recipient, target[0] if target[1] != "次" else 1, tuple(used)
            )
            if verdict:
                return verdict
    if not used:
        return Match("待证", tuple(rows), ("主体、行为阶段或结果缺少对应实证",))
    if missing:
        return Match("部分", tuple(used), ("尚有未完成的必要结果",), "、".join(missing))
    if condition not in _UNSPECIFIED | _PERSONAL | _WITNESS | (_CURRENT if delivery else set()):
        return _extra(chain, condition, who, result, objects, live, used)
    return Match("满足", tuple(used), ())
