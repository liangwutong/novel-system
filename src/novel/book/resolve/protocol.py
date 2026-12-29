"""I02. Proposals reference the frozen I01 item map. They cannot publish identities."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from novel.book.extract.protocol import Number, Text
from novel.gateway.schema import StrictModel


class Name(StrictModel):
    候选号: Number
    原称: Text
    类别: Literal["人物", "势力", "地点", "物件", "规则", "事项", "未说明"]
    说者: Text
    听者: Text
    场合: Text
    任期: Text
    身份: Literal["原件", "复制品", "前任", "继任", "未说明"]
    互斥候选: list[Number]

    @property
    def collective_reference(self):
        # Indefinite plural subjects are useful predicates' context, never a new person.
        return self.类别 == "人物" and bool(
            re.fullmatch(
                r"[他她它我你]们|双方|众人|[二两三四五六七八九十几数多]+人|[一二两几]群.{1,6}",
                normalized(self.原称),
            )
        )


class Proof(StrictModel):
    候选号: Number
    段号: Number
    引句: Text


class Edge(StrictModel):
    来源候选号: Number
    事项序号: Number
    首项: Text
    次项: Text
    关系: Literal["取值", "差值", "先于"]
    时间锚: Text


class Group(StrictModel):
    候选号: list[Number]
    决定: Literal["归为同一对象", "保持不同", "关联两项要求", "明确修订", "暂待辨认"]
    保留对象: list[Number]
    原称: list[Name]
    适用范围: Text
    段号与引句: list[Proof]
    关系: list[Edge]
    新旧编号: list[Number]


class Uncertain(StrictModel):
    候选号: Number
    可能读法: list[Text]
    可能所指: list[Number]
    缺证: Text
    影响: Text


class Proposal(StrictModel):
    关联: list[Group]
    未定项: list[Uncertain]
    未处理编号: list[Number]


@dataclass(frozen=True, slots=True)
class Condition:
    owner: int
    position: int
    lhs: int | None
    rhs: int | None
    relation: str
    low_state: str
    low: int | None
    high_state: str
    high: int | None
    unit: str
    activation: str
    anchor: str

    @property
    def allow_same_chapter(self):
        return self.relation == "先于" and self.low is None and self.high is None

    @property
    def pending(self):
        return (
            self.lhs is None
            or self.relation != "取值"
            and self.rhs is None
            or self.anchor in ("待查", "未说明")
            or not self.allow_same_chapter
            and "待查" in (self.low_state, self.high_state)
            or self.unit == "未说明"
            and self.relation != "先于"
        )


IDENTITY = re.compile(r"又名|别名|化名|本名|原名|即是|正是|同一|又称|亦称|也叫|改名|改称")
REVISION = re.compile(r"修订|替代|取代|改为|改成|更正|取消|作废|撤销")


def normalized(text):
    return unicodedata.normalize("NFKC", text).strip().casefold()


def _bound(text):
    if text == "无界":
        return "无界", None
    if re.fullmatch(r"-?[0-9]{1,19}", text) and -(2**63) <= int(text) < 2**63:
        return "整数", int(text)
    return "待查", None


def matches_endpoint(source, owner, target, *, sequence=False):
    if source.isdecimal():
        return (target.batch, str(target.local_no)) == (owner.batch, source)
    body = target.item.原称与内容
    label = normalized(source)
    if source == "未说明":
        return False
    if label in {normalized(t) for t in (body.原称, body.动作, body.内容)}:
        return True
    # Offer a compound event label only if both its fields and the literal
    # occurrence agree. The I02 choice and I03 comparison are still required.
    if not sequence or "未说明" in (body.原称, body.动作) or body.否定 != "否":
        return False
    phrase = body.原称 + body.动作
    return (
        label == normalized(phrase)
        or body.内容 != "未说明"
        and label == normalized(phrase + body.内容)
    ) and any(label in normalized(p.原句) for p in target.item.段号与原句)


def _endpoint(source, ref, owner, candidates, members, sequence):
    if ref == "未说明":
        return None
    if not ref.isascii() or not ref.isdecimal() or len(ref) > 19 or int(ref) not in members:
        raise ValueError
    n = int(ref)
    if not matches_endpoint(source, owner, candidates[n], sequence=sequence):
        raise ValueError
    return n


def _condition(owner, index, source, edges, candidates):
    lhs = rhs = None
    anchor = "待查"
    if (owner, index) in edges:
        edge, members = edges.pop((owner, index))
        if edge.关系 != source.关系:
            raise ValueError
        sequence = source.关系 == "先于"
        lhs = _endpoint(source.首项, edge.首项, candidates[owner], candidates, members, sequence)
        rhs = _endpoint(source.次项, edge.次项, candidates[owner], candidates, members, sequence)
        if (
            source.关系 == "取值"
            and (rhs is not None or source.次项 != "未说明")
            or lhs is not None
            and lhs == rhs
        ):
            raise ValueError
        anchor = edge.时间锚
    lo, low = _bound(source.下界)
    hi, high = _bound(source.上界)
    if low is not None and high is not None and low > high:
        raise ValueError
    if source.关系 == "先于" and any(
        s not in ("未说明", "无界") for s in (source.下界, source.上界)
    ):
        anchor = "待查"
    return Condition(
        owner, index, lhs, rhs, source.关系, lo, low, hi, high, source.单位, source.启用条件, anchor
    )


def _invalid_source(group, ids, candidates):
    names = {p.候选号: p for p in group.原称}
    if len(group.原称) != len(ids) or names.keys() != ids:
        return "profile_ids"
    for n, p in names.items():
        original = candidates[n].item.原称与内容
        if p.原称 != original.原称:
            return "name"
        if p.说者 != original.说者:
            return "speaker"
        if not set(p.互斥候选) <= candidates.keys() - {n}:
            return "exclusion"
    if {p.候选号 for p in group.段号与引句} != ids:
        return "quote_ids"
    for p in group.段号与引句:
        if not any(
            p.段号 == s.段号 and p.引句 == s.原句 for s in candidates[p.候选号].item.段号与原句
        ):
            return "quote"


def sole_mention(candidate):
    """I01 spans have been checked against the original text before resolution."""
    name = candidate.item.原称与内容.原称
    quotes = candidate.item.段号与原句
    if name == "未说明" or not candidate.evidence or len(candidate.evidence) != len(quotes):
        return None
    locations = set()
    for proof, ev in zip(quotes, candidate.evidence, strict=True):
        at = proof.原句.find(name)
        if at < 0:
            continue
        if proof.原句.find(name, at + 1) >= 0 or ev.end - ev.start != len(proof.原句):
            return None
        locations.add((ev.local_id, ev.paragraph, proof.段号, ev.start + at, name))
    return locations.pop() if len(locations) == 1 else None


def compatible_profiles(profiles, ids):
    kinds = {p.类别 for p in profiles}
    if len(kinds) != 1 or kinds & {"未说明", "事项"}:
        return False
    if any(p.collective_reference or ids.intersection(p.互斥候选) for p in profiles):
        return False
    roles = {p.身份 for p in profiles}
    if {"前任", "继任"} <= roles or {"原件", "复制品"} <= roles:
        return False
    return True


def compatible_context(profiles):
    return all(
        len({getattr(p, key) for p in profiles} - {"未说明"}) <= 1
        for key in ("说者", "听者", "场合", "任期")
    )


def _same(group, ids, candidates):
    if len(ids) < 2 or len(group.保留对象) != 1 or group.保留对象[0] not in ids:
        return False
    if not compatible_profiles(group.原称, ids):
        return False
    # A name or an office alone is insufficient. Require a quoted identity bridge
    # for each other spelling, then leave interpretation to the independent I03.
    aliases = {p.候选号: p.原称 for p in group.原称}
    if any(
        name == "未说明"
        or not any(q.候选号 == n and q.引句.count(name) == 1 for q in group.段号与引句)
        for n, name in aliases.items()
    ):
        return False
    witnesses = [
        q.引句
        for q in group.段号与引句
        if IDENTITY.search(q.引句)
        and not re.search(r"并非|不是|非同一|不同|疑似|可能|假设", q.引句)
    ]
    keep = aliases[group.保留对象[0]]
    if len(set(aliases.values())) == 1:
        shared = {sole_mention(candidates[n]) for n in ids}
        if None not in shared and len(shared) == 1:
            # Co-reference only, not a licence to discard one of the predicates.
            return compatible_context(group.原称)
        return any(
            re.search("同一人|同一件|同一名|同一位|同一个", s) and keep in s for s in witnesses
        )
    return all(
        any(keep in text and name in text for text in witnesses) for name in aliases.values()
    )


def _revision(group, ids, candidates):
    if len(ids) != 2 or len(group.新旧编号) != 2 or set(group.新旧编号) != ids:
        return False
    new, old = group.新旧编号
    before = candidates[old].item.原称与内容
    return group.保留对象 == [new] and any(
        q.候选号 == new
        and REVISION.search(q.引句)
        and not re.search(r"没有|不得|并未|不改|取消修订|考虑|可能", q.引句)
        and any(x != "未说明" and x in q.引句 for x in (before.动作, before.内容))
        for q in group.段号与引句
    )


def verify(value: Proposal, candidates) -> tuple[Condition, ...] | None:
    """Unresolved claims stay visible for I03. Invalid cross-references block the whole part."""

    result = assess(value, candidates)
    return None if isinstance(result, str) else result


def assess(value: Proposal, candidates) -> tuple[Condition, ...] | str:
    """Only fixed diagnostic labels may leave the validator on rejection."""
    unknown = set(value.未处理编号)
    if len(unknown) != len(value.未处理编号) or not unknown <= candidates.keys():
        return "unknown"
    covered, identity, pending = set(), set(), set()
    edges, revisions, profiles = {}, {}, {}
    for group in value.关联:
        ids = set(group.候选号)
        if not ids or len(ids) != len(group.候选号) or not ids <= candidates.keys() - unknown:
            return "group_ids"
        if reason := _invalid_source(group, ids, candidates):
            return reason
        if any(profiles.setdefault(p.候选号, p) != p for p in group.原称):
            return "profile_conflict"
        covered.update(ids)
        action = group.决定
        if action in ("保持不同", "归为同一对象", "暂待辨认"):
            if identity & ids:
                return "duplicate_identity"
            identity.update(ids)
        if action == "归为同一对象" and not _same(group, ids, candidates):
            return "merge"
        if action == "暂待辨认":
            if group.保留对象:
                return "pending_keep"
            pending.update(ids)
        if action in ("保持不同", "关联两项要求") and sorted(group.保留对象) != sorted(ids):
            return "keep"
        if action == "明确修订":
            if not _revision(group, ids, candidates):
                return "revision"
            new, old = group.新旧编号
            if old in revisions or new in revisions.values():
                return "revision"
            revisions[old] = new
        elif group.新旧编号:
            return "revision_ids"
        if (action == "关联两项要求") != bool(group.关系):
            return "relation"
        for e in group.关系:
            key = e.来源候选号, e.事项序号
            if key in edges or e.来源候选号 not in ids:
                return "edge"
            edges[key] = (e, ids)
    if covered | unknown != candidates.keys() or sorted(p.候选号 for p in value.未定项) != sorted(
        pending
    ):
        return "coverage"
    if any(
        not p.可能读法
        or not set(p.可能所指) <= candidates.keys() - {p.候选号}
        or len(set(p.可能所指)) != len(p.可能所指)
        for p in value.未定项
    ):
        return "pending"
    for old in revisions:
        visited = set()
        while old in revisions:
            if old in visited or old in pending or revisions[old] in pending:
                return "cycle"
            visited.add(old)
            old = revisions[old]
    try:
        conditions = []
        for n, candidate in candidates.items():
            for i, source in enumerate(candidate.item.关联事项, 1):
                if (n, i) not in edges and n not in (pending | unknown):
                    return "missing_edge"
                rule = _condition(n, i, source, edges, candidates)
                if pending.intersection((rule.lhs, rule.rhs, rule.owner)) and rule.anchor != "待查":
                    return "anchor"
                conditions.append(rule)
        return "extra_edge" if edges else tuple(conditions)
    except ValueError:
        return "condition"
