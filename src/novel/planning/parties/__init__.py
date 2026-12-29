"""H12: admit one S03/S04 at a time. No story facts are written by these projections."""

from dataclasses import asdict, dataclass, replace
from typing import Literal

from novel.gateway.tools.protocol import fingerprint, require
from novel.planning.bounds import Interval
from novel.planning.design import Fact, State, Trial
from novel.planning.resources import Flow, Use
from novel.prompts.compile.model import canonical


@dataclass(frozen=True)
class Matter:
    kind: str
    actor: str
    target: str
    effect: str
    terms: tuple[str, ...] = ()

    @property
    def key(self):
        # Recall the effect even if the name, cost, tools or quantity differ.
        return ("能力" if self.kind == "复试" else self.kind), self.actor, self.target, self.effect


@dataclass(frozen=True, repr=False)
class Proof:
    source: str
    event: str
    matter: Matter
    since: int
    status: Literal["证实", "否决", "单次", "失败", "受阻", "代办", "待证"] = "证实"
    end: int | None = None
    sites: tuple[str, ...] = ()
    overrides: tuple[str, ...] = ()
    detail: str = ""

    def applies(self, day, site):
        return (
            self.since <= day
            and (self.end is None or day <= self.end)
            and (not self.sites or site in self.sites)
        )

    def fact(self):
        m = self.matter
        kind = "已发生"
        if self.status == "待证" or m.kind == "预期":
            kind = "未决"
        elif m.kind in ("目标", "立场"):
            kind = "意愿"
        elif m.kind in ("代表权", "同意", "认定", "许可"):
            kind = "授权"
        site = "、".join(self.sites) or "不限辖区"
        replaces = "覆盖" + "、".join(self.overrides) if self.overrides else ""
        detail = "；".join(
            x
            for x in (
                self.event,
                m.kind,
                m.effect,
                *m.terms,
                site,
                self.status,
                replaces,
                self.detail,
            )
            if x
        )
        return Fact(
            m.actor,
            m.target,
            detail,
            f"{self.since}至{self.end if self.end is not None else '无明示截止'}",
            m.actor if m.kind == "所知" else "规划私有",
            kind,
            self.source,
        )


@dataclass(frozen=True)
class Charge:
    source: str
    event: str
    allocation: Flow | Use


@dataclass(frozen=True)
class Question:
    card: Literal["S03", "S04"]
    day: int
    site: str
    needs: tuple[Matter, ...]
    topic: str = ""
    parties: tuple[str, ...] = ()
    proposal: Proof | None = None
    charges: tuple[Charge, ...] = ()


@dataclass(frozen=True)
class Report:
    records: tuple[Proof, ...]
    verdicts: tuple[str, ...]
    conflicts: tuple[str, ...]
    missing: tuple[str, ...]

    @property
    def ready(self):
        return not (self.conflicts or self.missing) and all(v == "适用" for v in self.verdicts)


def _judge(need, q, records, cited):
    # Apply overrides *before* restricting proof to what the model cited.
    exact = [
        r
        for r in records
        if r.matter.key == need.key and r.matter.terms == need.terms and r.applies(q.day, q.site)
    ]
    retired = {event for r in exact if r.status in ("证实", "否决") for event in r.overrides}
    active = [r for r in exact if r.event not in retired]
    if any(r.status == "否决" for r in active):
        return "待证" if any(r.status == "证实" for r in active) else "冲突"
    support = [r for r in active if cited is None or r.source in cited]
    if any(r.status == "证实" for r in support):
        return "适用"
    if need.kind in ("能力", "复试") and any(r.status == "单次" and r.sites for r in support):
        return "适用" if need.kind == "复试" else "复试"
    return "待证"


def _contradicts(p, r):
    if p.matter.key != r.matter.key or p.matter.terms and p.matter.terms != r.matter.terms:
        return False
    if p.sites and r.sites and set(p.sites).isdisjoint(r.sites):
        return False
    if p.end is not None and p.end < r.since or r.end is not None and r.end < p.since:
        return False
    return r.status in (("证实", "单次") if p.status == "否决" else ("否决", "受阻"))


def assess(q, records, *, cited=None):
    keys = {need.key for need in q.needs}
    if q.proposal:
        keys.add(q.proposal.matter.key)
    visible = tuple(
        r
        for r in records
        if r.since <= q.day
        and (
            r.matter.key in keys
            or (
                q.card == "S04"
                and r.matter.effect == q.topic
                and r.matter.actor in q.parties
                and r.matter.kind
                in ("目标", "立场", "预期", "所知", "关系", "得失", "控制", "机会")
            )
        )
    )
    conflicts = tuple(r.event for r in visible if q.proposal and _contradicts(q.proposal, r))
    missing = ()
    if q.card == "S04":
        require(q.topic and len(set(q.parties)) >= 2, "not_multiple_parties")
        goals = {
            r.matter.actor
            for r in visible
            if r.matter.kind == "目标"
            and r.matter.effect == q.topic
            and _judge(r.matter, q, visible, cited) == "适用"
        }
        missing = tuple(actor for actor in q.parties if actor not in goals)
    return Report(visible, tuple(_judge(n, q, visible, cited) for n in q.needs), conflicts, missing)


@dataclass(frozen=True)
class _Decision:
    allowed: bool
    stamp: str
    route: Trial | None = None

    def check(self):
        if self.allowed and (self.route is None or self.route.check()):
            return self.seal()
        return None

    def seal(self):
        if not self.allowed:
            return None
        return fingerprint([self.stamp, self.route.seal()]) if self.route else self.stamp


@dataclass
class Parties:
    """H10 callback pair over the same authorized book projection."""

    questions: dict[int, Question]
    records: tuple[Proof, ...]
    schedule: Trial | None = None

    def read(self, c, node):
        if node.number not in self.questions:
            require(node.data.get("卡号") not in ("S03", "S04"), "missing_specialty")
            return State("父项")
        q = self.questions[node.number]
        require(node.role == "P05" and node.data["卡号"] == q.card, "wrong_specialty")
        r = assess(q, self.records)
        notes = [f"时点{q.day}，辖区{q.site}。拟议分配及例外不作为既成事实。"]
        notes.extend(
            f"{n.actor}的{n.kind}·{n.effect}：{v}" for n, v in zip(q.needs, r.verdicts, strict=True)
        )
        facts = [x.fact() for x in r.records]
        if q.proposal:
            facts.append(replace(q.proposal.fact(), kind="未决"))
            notes.extend("与拟案冲突：" + event for event in r.conflicts)
        notes.extend("缺当事人目标：" + name for name in r.missing)
        facts.extend(
            Fact(
                "拟议分配",
                a.event,
                canonical(asdict(a.allocation)),
                str(q.day),
                "规划私有",
                "未决",
                a.source,
            )
            for a in q.charges
        )
        return State(
            fingerprint([asdict(q), asdict(r)]), tuple(facts), tuple(notes), resource_bound=True
        )

    def trial(self, node, value):
        if node.role == "P06":
            # Only the local ordinals actually consumed by this proposal can spend.
            selected = sorted(set(value.实际用到的子项) & self.questions.keys())
        elif node.number in self.questions:
            selected = [node.number]
            q = self.questions[node.number]
            cited = {e.材料编号 for e in value.本书依据}
            if not assess(q, self.records, cited=cited).ready or any(
                a.source not in cited for a in q.charges
            ):
                return _Decision(False, "缺证")
        else:
            return None
        charges = [a for i in selected for a in self.questions[i].charges]
        stamp = fingerprint([selected, [asdict(a) for a in charges]])
        if not charges:
            return _Decision(True, stamp)
        base = self.schedule
        if base is None or base.terms.resources is None:
            return _Decision(False, stamp)
        res = base.terms.resources
        extra = [a.allocation for a in charges]
        require(all(isinstance(a, (Flow, Use)) for a in extra), "bad_party_charge")
        merged = replace(
            res,
            source=fingerprint([res.source, stamp]),
            flows=res.flows + tuple(a for a in extra if isinstance(a, Flow)),
            uses=res.uses + tuple(a for a in extra if isinstance(a, Use)),
        )
        return _Decision(True, stamp, replace(base, terms=replace(base.terms, resources=merged)))


@dataclass(frozen=True)
class Pending:
    action: str
    actor: str
    window: Interval
    sites: tuple[str, ...] = ()
    messages: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    results: tuple[str, ...] = ()


def first_contacts(pending, span, *, actors=(), sites=(), messages=(), resources=(), results=()):
    """One trigger window. Return all ties at each party's first decision, never advance them."""
    keys = tuple(map(set, (sites, messages, resources, results)))
    hits = []
    earliest = {}
    for p in pending:
        tick = max(span.low, p.window.low)
        if not span.contains(tick) or not p.window.contains(tick):
            continue
        groups = p.sites, p.messages, p.resources, p.results
        if p.actor not in actors and all(
            k.isdisjoint(g) for k, g in zip(keys, groups, strict=True)
        ):
            tick = p.window.high
            if tick is None or not span.contains(tick):
                continue
        hits.append((tick, p))
        earliest[p.actor] = min(earliest.get(p.actor, tick), tick)
    return tuple(sorted((t, p.action) for t, p in hits if t == earliest[p.actor]))
