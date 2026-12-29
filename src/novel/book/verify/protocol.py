"""I03 adjudication. Declared omissions may trigger a local repair, malformed evidence never can."""

import re
import unicodedata
from typing import Literal

from novel.book.extract.protocol import Number, Text, _locate
from novel.gateway.schema import StrictModel

from . import lengths
from .lengths import _number


class Reading(StrictModel):
    段号: Number
    必要含义: Text
    仍可有的读法: list[Text]


class Independent(StrictModel):
    独读: list[Reading]


class Verdict(StrictModel):
    来源段号: Number
    候选号或漏项: Text
    原句: Text
    判定: Literal["原文支持", "漏提", "解释过强", "指代未定", "冲突", "无须登记"]
    理由: Text
    被影响事项: list[Number]


class Comparison(StrictModel):
    逐项核对: list[Verdict]
    结论: Literal["可发布", "需局部重提", "材料不足", "委托相互冲突"]
    范围: list[Number]
    待补原句: list[Number]


HARD = {"未来硬要求", "禁令"}
_PROHIBIT = re.compile("不得|禁止|不能|不可|不许|严禁")
_IF = re.compile("除非|例外|如果|倘若|仅当|只有|但若|若是")
_OBLIGATION = re.compile("必须|务必|须|一定要|不得不")
_LIMIT = re.compile(
    r"(最多|不超过|至多|最迟|不晚于|上限|最少|不少于|至少|下限|不早于)(?:[为是到在第：: ]*)([0-9零〇一二三四五六七八九十百千万亿两]+(?:,[0-9]{3})*)(?![0-9零〇一二三四五六七八九十百千万亿两]|[.]\d)"
)
_UPPER = {"最多", "不超过", "至多", "最迟", "不晚于", "上限"}


def mismatch(item, text):
    """Conservative vetoes, never a positive interpretation of natural language."""
    body = item.原称与内容
    terms = lengths.declared(text)
    if lengths.concerns_extent(item, text):
        if item.类别 != "偏好" or item.关联事项 or body.内容 not in text:
            return True
        return bool(terms) and lengths.claim(item, text) is None
    if item.类别 not in HARD:
        return False
    if body.性质 in ("人物说法", "假想", "例子") or (terms and body.动作 not in text):
        return True
    clause = next((c for c in re.split("[，。；]", text) if body.动作 in c), text)
    if item.类别 == "未来硬要求" and (
        _PROHIBIT.search(clause)
        and "不得不" not in clause
        or re.search("可以|可公开|可选择|允许|建议|可能", clause)
        and not _OBLIGATION.search(clause)
    ):
        return True
    if item.类别 == "禁令" and body.否定 != "是" and _PROHIBIT.search(text):
        return True
    if _IF.search(text):
        values = [body.条件, *(r.启用条件 for r in item.关联事项)]
        if not any(x != "未说明" and x in text for x in values):
            return True
    for cue, num in _LIMIT.findall(unicodedata.normalize("NFKC", clause if terms else text)):
        upper = cue in _UPPER
        n = _number(num)
        if n < 0 or not any(
            (r.上界 if upper else r.下界) == str(n)
            or (r.关系 == "差值" and (r.下界 if upper else r.上界) == str(-n))
            for r in item.关联事项
        ):
            return True
    return False


def conflicting(a, b):
    if {a.类别, b.类别} != HARD or a.适用时点或章位 != b.适用时点或章位:
        return False

    def scope(item):
        v = item.原称与内容
        return (v.原称, v.动作, v.条件, v.说者, tuple(r.启用条件 for r in item.关联事项))

    actor, action, *_ = scope(a)
    return (
        "未说明" not in (actor, action)
        and scope(a) == scope(b)
        and not any(re.search("除非|例外|除外", p.原句) for item in (a, b) for p in item.段号与原句)
    )


def ambiguous(row):
    return row.missing or row.citation and _PROHIBIT.search(row.citation.quote)


def misplaced(item, text):
    """Veto an explicit inversion or a single token assigned to both name and verb."""
    if item.类别 == "前史" and re.match(
        r"^(?:开篇|开场|故事开始)(?:之|以)?后", item.适用时点或章位.故事时间.strip()
    ):
        return True
    name, action = item.原称与内容.原称, item.原称与内容.动作
    return (
        min(len(name), len(action)) > 1
        and "未说明" not in (name, action)
        and name[-1] == action[0]
        and text.count(name) == text.count(action) == 1
        and text.index(name) + len(name) - 1 == text.index(action)
    )


def assess(report, scope, state, rows):
    """A verdict must point to the exact I01 occurrence or to a genuinely empty/missed sentence."""
    owned = set(scope["paragraphs"])
    if "late" in scope:
        plan = state.deferred.get(scope["late"])
        if (
            not plan
            or not scope["retry"]
            or (plan["mode"] == "I01" and not scope.get("recheck"))
            or (plan["mode"] == "I02" and not set(plan["ids"]) <= set(scope["ids"]))
            or not set(plan["review"]) <= owned
            or {n for batch in state.corrections for n, _ in batch["旧项"]} != set(plan["replace"])
            or any(n in state.candidates for n in plan["replace"])
            or set(scope["ids"])
            != {
                n
                for n, c in state.candidates.items()
                if any(p.段号 in owned for p in c.item.段号与原句)
            }
        ):
            return None
    if (
        sorted(report.范围) != sorted(owned)
        or not set(report.待补原句) <= owned
        or len(set(report.待补原句)) != len(report.待补原句)
    ):
        return None
    pairs = {(p.段号, n, p.原句) for n in scope["ids"] for p in state.candidates[n].item.段号与原句}
    # A scale preference must not disappear or be converted into a hard condition.
    uncovered = {p: lengths.declared(rows[p].citation.quote) for p in owned if rows[p].citation}
    body_rules = {r.owner for r in state.conditions if r.unit == "字" and r.anchor.endswith("正文")}
    seen = set()
    disputes = (
        {(p, q) for batch in state.corrections for p, q in batch.get("未明示待核", [])}
        if scope.get("explicit_only") and scope.get("recheck")
        else set()
    )
    judged = set()
    conflict = {}
    repair, link, missing, open_items, paused = set(), set(), set(), set(), set()
    for row in report.逐项核对:
        pos, raw = row.来源段号, row.候选号或漏项
        others = set(row.被影响事项)
        if pos not in owned or not others <= set(scope["ids"]):
            return None
        if raw in ("漏项", "无须登记"):
            if (pos, raw, row.原句) in seen:
                return None
            seen.add((pos, raw, row.原句))
            disputed = (pos, row.原句) in disputes
            if disputed:
                if (pos, row.原句) in judged:
                    return None
                judged.add((pos, row.原句))
            if raw == "无须登记" and (
                row.判定 != "无须登记" or not disputed and any(a == pos for a, _, _ in pairs)
            ):
                return None
            if raw == "漏项" and row.判定 != "漏提":
                return None
            segment = rows[pos]
            if segment.citation and segment.citation.quote.strip():
                if not _locate(segment, row.原句):
                    return None
            elif row.原句 != "（空段）" or raw != "无须登记":
                return None
            if raw == "漏项":
                missing.add(pos)
            continue
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
            return None
        n = int(raw)
        key = (pos, n, row.原句)
        if key in seen or key not in pairs:
            return None
        seen.add(key)
        item = state.candidates[n].item
        if row.判定 == "冲突":
            conflict.setdefault(n, set()).update(others)
        elif (
            row.判定 in ("漏提", "解释过强")
            or mismatch(item, row.原句)
            or ("opening" in scope and misplaced(item, row.原句))
        ):
            repair.add(n)
        elif row.判定 == "指代未定" or n in state.uncertain:
            link.add(n)
        elif row.判定 != "原文支持":
            return None
        elif n in body_rules:
            repair.add(n)
        elif item.类别 == "偏好" and not item.关联事项:
            uncovered[pos].discard(lengths.claim(item, row.原句))
    missing.update(p for p, limits in uncovered.items() if limits)
    if not pairs <= seen or {r[0] for r in seen} != owned or judged != disputes:
        return None
    if bool(conflict) != (report.结论 == "委托相互冲突"):
        return None
    for n, others in conflict.items():
        if not any(
            n in conflict.get(j, ())
            and conflicting(state.candidates[n].item, state.candidates[j].item)
            for j in others
        ):
            return None
        paused.update(p.段号 for p in state.candidates[n].item.段号与原句)
    # An unreported hard contradiction cannot silently become two approved obligations.
    for i, j in scope.get("opposed", []):
        if i not in conflict and j not in conflict and not ({i, j} & (repair | link)):
            link.update((i, j))
    for r in state.conditions:
        if r.owner not in scope["ids"] or not r.pending:
            continue
        if not r.allow_same_chapter and "待查" in (r.low_state, r.high_state):
            repair.add(r.owner)
        else:
            link.add(r.owner)
    if any(rows[n].missing for n in owned):
        paused.update(n for n in owned if rows[n].missing)
    if report.结论 == "需局部重提" and not (repair or missing or link):
        return None
    if report.结论 == "材料不足" and not (report.待补原句 or link or missing):
        return None
    if scope["retry"]:
        for n in link | repair:
            item = state.candidates[n].item
            if (
                item.类别 in HARD
                or n in repair
                or (n in state.uncertain and item.类别 not in {"明确留白", "偏好", "可选办法"})
            ):
                paused.update(p.段号 for p in item.段号与原句)
            open_items.add(n)
        paused.update(missing)
        paused.update(report.待补原句)
        repair.clear()
        link.clear()
        missing.clear()
    bad = set(conflict) | open_items | link | repair
    return dict(
        repair=sorted(repair),
        link=sorted(link - repair),
        missing=sorted(missing),
        paused=sorted(paused),
        unresolved=sorted(open_items),
        approved=sorted(set(scope["ids"]) - bad),
    )
