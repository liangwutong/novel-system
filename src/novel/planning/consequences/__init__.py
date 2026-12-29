"""H14. Private S07/S08 material for the P05 node already admitted by H09."""

from dataclasses import dataclass, replace

from novel.core.material import Domain, Status
from novel.core.material.model import check
from novel.gateway.tools.protocol import fingerprint
from novel.memory.continuity import _inside
from novel.memory.inquiry import Topic
from novel.memory.search import Search
from novel.planning.design import Fact, State
from novel.planning.split import Brief
from novel.planning.split.items import digest
from novel.workflow import graph

from .archive import Report, promises, read

__all__ = ["Report", "read", "topic", "Materials", "shared", "promises"]


def topic(search, parent, number, query, *, coverage=()):
    """One H02 question. Optional precedents never displace a hard proof."""
    found = search.ask(parent, query)
    check(found.status in (Status.OK, Status.EMPTY), found.reason or "history_unavailable")
    return Topic(
        number,
        query.text,
        "核对独立结果和确切原句" if coverage else "核对当时条件、旧选择与反例",
        query,
        hard=bool(coverage),
        coverage=coverage,
        known=found.hits[:3],
    )


def _source(materials, q):
    return next((label for label, passage in materials.items() if _inside(q, (passage,))), None)


def _effects(report, event, people, materials, notes):
    trace = report.trace(event, people, notes=notes)
    anchor = _source(materials, trace.event.row.source)
    check(anchor, "missing_event_source")
    facts = []
    seen = set()

    def add(e, label):
        if not e or e.event in seen:
            return
        m = _source(materials, e.row.source)
        if m:
            item = e.row.item
            seen.add(e.event)
            kind = "已发生"
            if e in report.projection.unresolved:
                kind = "未决"
            elif item.种类 == "言语":
                kind = "行动"
            elif item.种类 == "行动" and item.附项.动作.endswith("意图"):
                kind = "意愿"
            facts.append(
                Fact(
                    item.主体,
                    item.对象,
                    f"{label}·{item.种类}：{item.前态}→{item.后态}",
                    f"第{e.chapter}章·{item.时点}",
                    "仅限本次原句",
                    kind,
                    m,
                )
            )

    add(trace.event, "阶段结果")
    for person, h in trace.people.items():
        actor = f"实体{person}"
        add(h.start, "此前处境")
        for e in h.choices:
            add(e, "此前选择")
        for e in h.effects:
            add(e, "后续记录，因果待核")
        if person in trace.beneficiaries:
            facts.append(
                Fact(
                    actor,
                    trace.event.row.item.对象,
                    "实收仅证明本次交接，不推定再分配权",
                    f"第{trace.event.chapter}章",
                    "本人",
                    "已发生",
                    anchor,
                )
            )
        messages = [k for k in h.knowledge if k.event in seen]
        if not messages:
            facts.append(
                Fact(
                    actor,
                    "本次结果",
                    "未证获知，行动需另有来源",
                    "截至当前",
                    "本人",
                    "未决",
                    anchor,
                )
            )
        for k in messages:
            proof = next(e for e in report.projection.events if e.event == k.event)
            facts.append(
                Fact(
                    actor,
                    k.text,
                    f"{k.path or k.role}·{k.stance or '态度未证'}",
                    f"第{proof.chapter}章·{proof.row.item.时点}",
                    "本人",
                    "已发生",
                    _source(materials, proof.row.source),
                )
            )
    for pending in report.projection.pending:
        source = _source(materials, pending.row.source)
        if source and pending.chapter == trace.event.chapter:
            item = pending.row.item
            facts.append(
                Fact(
                    "、".join(item.在场者),
                    item.事项,
                    item.已到哪一步,
                    f"第{pending.chapter}章",
                    "当时在场者",
                    "未决",
                    source,
                )
            )
    for i in trace.downstream:
        a = report.plan.graph.actions[i]
        facts.append(
            Fact(
                "、".join(a.执行者),
                a.行动.简称,
                "复核依赖、权限与占用，不能假定已执行",
                a.最迟核对处,
                "仅规划",
                "未决",
                anchor,
            )
        )
    return facts, trace.downstream


def _end(report, materials):
    route = report.ending(tuple(materials.values()))
    check(not route.missing, "required_evidence")
    g = report.plan.graph
    facts = []
    for d in report.responsibilities.values():
        action = g.actions[d.result.action]
        outcome = g.outcomes[d.result]
        label = _source(materials, d.record)
        when = f"第{d.low}至{d.high}章"
        facts.append(
            Fact(
                "、".join(action.执行者),
                outcome.完成标准,
                f"指定结果{d.result.item}·{d.status}·{action.可改范围.保留边界}",
                when,
                "、".join(outcome.受众) or "未说明",
                "已发生" if d.events else "未决",
                label,
            )
        )
        for e in d.events:
            facts.append(
                Fact(
                    e.row.item.主体,
                    e.row.item.对象,
                    "履行依据，不能重开",
                    f"第{e.chapter}章",
                    "读者",
                    "已发生",
                    _source(materials, e.row.source),
                )
            )
    for i, n in route.actions:
        action = g.actions[i]
        why = " 或 ".join(" 且 ".join(f"{p.引用}·{p.条件}" for p in group) for group in action.前提)
        facts.append(
            Fact(
                "、".join(action.执行者),
                action.行动.简称,
                f"逆查前提：{why or '无附加前提'}。可改：{action.可改范围.可变处}",
                action.最迟核对处,
                "仅规划",
                "未决",
                _source(materials, report.responsibilities[n].record),
            )
        )
    return facts, tuple(i for i, _ in route.actions)


@dataclass(frozen=True, repr=False)
class Materials:
    search: Search
    parent: int
    brief: Brief
    event: int | None = None
    people: tuple[int, ...] = ()
    resource_bound: bool = False
    confirmed: tuple = ()

    def __call__(self, c, node):
        card = node.data.get("卡号")
        if card not in ("S07", "S08"):
            check(node.role != "P05", "wrong_specialty")
            return State(self.brief.objective)
        row = graph.current(c, self.search.book, node.task)
        v = self.search.authority(c, row)
        check(
            row["parent"] == self.parent
            and v
            and node.role == v.role == "P05"
            and v.task == node.task
            and v.snapshot == graph.head(c, self.search.book)
            and v.allowed is None
            and v.cutoff == v.snapshot.last_chapter
            and v.day is None
            and v.viewpoint is None,
            "private_scope",
        )
        chosen = {
            f"M{i}": q
            for i, q in enumerate(self.brief.materials, 1)
            if f"M{i}" in node.data["输入"]
        }
        check(
            [digest(chosen[n]) for n in node.data["输入"] if n in chosen] == node.data["许可段"],
            "wrong_materials",
        )
        report = read(c, self.search.store, v.snapshot)
        if card == "S07":
            notes = tuple(
                n
                for n in v.notes
                if n.recorded <= v.cutoff
                and n.revision <= v.snapshot.memory
                and any(
                    q.source.domain == Domain.FINAL
                    and q.source.local_id == n.position[0]
                    and any(s.paragraph == n.position[1] for s in q.spans)
                    for q in chosen.values()
                )
            )
            facts, actions = _effects(report, self.event, self.people, chosen, notes)
            impact = "换段"
        else:
            facts, actions = _end(report, chosen)
            impact = "收束"
        for n, promise in promises(c, self.search.store, report.plan.graph, self.confirmed).items():
            if source := _source(chosen, promise.record):
                facts.append(
                    Fact(
                        f"承诺{n}",
                        promise.record.quote,
                        promise.status,
                        "前史",
                        "仅规划",
                        "已发生" if promise.evidence else "未决",
                        source,
                    )
                )
                for q in promise.evidence:
                    label = _source(chosen, q)
                    check(label, "required_evidence")
                    facts.append(
                        Fact(
                            f"承诺{n}",
                            q.quote,
                            "原履约依据，不重开",
                            "前史",
                            "仅规划",
                            "已发生",
                            label,
                        )
                    )
        for label, q in chosen.items():
            if q.source.domain == Domain.FINAL and not any(f.source == label for f in facts):
                facts.append(
                    Fact(
                        "读者",
                        "可比旧事",
                        "核对当时限制、新变化与反例，不据命中推定因果",
                        f"第{q.source.local_id}章",
                        "仅规划",
                        "未决",
                        label,
                    )
                )
        check(facts, "missing_specialty_facts")
        keep = ["已履行不再重开。只交父规划，不得签发终章许可。"]
        if card == "S08":
            keep.append(
                f"按现案尚有{report.left}章。核对人物选择、已兑现事项、未完行动和约定留白。按内容判断收束，不能按篇幅追赶或填充。"
            )
            keep.extend("普通未决，不得抵销硬要求：" + n.内容 for n in report.plan.proposal.未决项)
            if not report.responsibilities:
                keep.extend(
                    "可选终点：" + a.行动.描述
                    for i, a in report.plan.graph.actions.items()
                    if i not in report.actual
                )
        shared = any(len(report.plan.graph.actions[i].执行者) > 1 for i in actions)
        stamp = fingerprint(
            [card, report.plan.digest, v.snapshot.snapshot_id, self.event, self.people]
        )
        return State(
            stamp,
            tuple(facts),
            tuple(keep),
            impact,
            bool(self.brief.editable and report.left),
            self.resource_bound or shared,
        )


def shared(trial, actions, qualify):
    """Bind each required role and each independent outcome to an occupied H05 slot."""
    g = trial.actions
    terms = trial.terms
    r = terms.resources
    slots = {e.action: e for e in terms.events if e.when is None}
    if not actions or not r:
        return None
    decisions = []
    for i in sorted(set(actions)):
        if i not in slots or i not in g.actions or not g.actions[i].执行者:
            return None
        if not g.actions[i].预期结果:
            return None
        for actor in g.actions[i].执行者:
            uses = [
                u
                for u in r.uses
                if u.action == i and u.options == (actor,) and not u.pending and u.when is None
            ]
            if len(uses) != 1 or actor == "待证":
                return None
            for result in g.outcomes:
                if result.action == i:
                    proof = qualify(result, actor, uses[0], slots[i])
                    if not isinstance(proof, str) or not proof.strip():
                        return None
                    decisions.append((result, actor, proof))
    if not decisions:
        return None
    bound = replace(r, source=fingerprint([r.source, decisions]))
    return replace(trial, terms=replace(terms, resources=bound))
