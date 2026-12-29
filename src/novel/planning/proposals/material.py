"""Explicit common view. Neither private plan blocks nor a turn history are passed to A01."""

from dataclasses import asdict, dataclass

from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.memory import continuity
from novel.planning.book.materials import digest
from novel.planning.scale import guidance
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical


@dataclass(frozen=True)
class Boundary:
    views: tuple[str, ...]
    stops: tuple[str, ...]


@dataclass(frozen=True)
class Common:
    action: int
    focus: str
    boundary: Boundary
    facts: dict
    aliases: tuple
    citations: tuple
    fingerprint: str

    def material(self, inputs, card):
        source = RecordRef(
            inputs.snapshot.book_id,
            "分卷计划",
            inputs.position.volume.index,
            inputs.position.volume.graph.version,
        )

        def item(slot, value):
            return Block(slot, canonical(value), source, audience=(card,))

        terms = "只比较所选行动。六栏逐项引用共同别号。前提只引可用事实或本案先行结果。停点与长远影响分开，未证之事不补成事实。"
        if card == "A01":
            for k in ("选择范围", "硬条件", "起止", "视角"):
                yield item(k, self.facts[k])
            yield item("共同清单", self.facts["处境"])
        else:
            yield item("共同清单", self.facts)
        names = {}
        for alias, q in self.citations:
            names.setdefault(q, []).append(alias)
        for q, group in names.items():
            yield item("共同清单", dict(别号=group))
            yield Block("共同清单", q.quote, q, audience=(card,))
        yield item("比较约定" if card == "A01" else "比较要求", terms)


def evidence(c, store, inputs, views, parties):
    if not inputs.cue:
        return ()
    chain = continuity.read(c, store, inputs.snapshot, receipt=inputs.position.start_receipt)
    # Restrict to experiences actually available to every allowed point of view.
    available = None
    for person in views:
        if not person.startswith("实体"):
            return ()
        observed = {(x.event, x.citation) for x in chain.visible(int(person[2:])).events}
        available = observed if available is None else available & observed
    visible = {}
    for number, quote in available:
        visible.setdefault(number, []).append(quote)
    chosen = []
    for event in reversed(chain.projection.events):
        if event.chapter >= chain.last.chapter:
            continue
        if not parties.intersection({f"实体{p.entity}" for p in event.parties if p.entity}):
            continue
        for q in sorted(visible.get(event.event, ()), key=lambda x: canonical(asdict(x))):
            if q in chosen or q in inputs.cue.tail:
                continue
            chosen.append(q)
            if len(chosen) == 3:
                return tuple(chosen)
    return tuple(chosen)


def share(plan, inputs, action, boundary):
    pos = inputs.position
    g = pos.volume.graph
    target = g.actions[action]
    focus = next(k for k, v in inputs.upstream.items() if v == action)
    check(
        boundary.views
        and boundary.stops
        and all(v.strip() for v in boundary.stops)
        and all(v in ("全知", "旁观") or g.entities.get(v) == "人物" for v in boundary.views)
        and (not inputs.cue or boundary.views == (inputs.cue.viewpoint,)),
        "invalid_boundary",
    )
    parties = set(target.执行者 + target.对象)
    relevant = set(boundary.views)
    used = {k for k, _ in inputs.start}
    cited_by_action = set()
    for a in pos.actions:
        relevant.update((*a.执行者, *a.对象))
        cited_by_action.update(a.依据)
        cited_by_action.update(link.引用 for group in a.前提 for link in group)
    groups = {}
    cited = []
    for k, n in inputs.records.items():
        r = inputs.archive.records[n]
        if k not in used and not k.startswith("R"):
            if n not in inputs.valid_facts:
                continue
            related = any(f"实体{i}" in relevant for i in (r.subject, r.target) if i)
            if not related and f"记录{n}" not in cited_by_action:
                continue
        groups[k] = dict(
            性质=r.kind,
            时点=r.story,
            主体=r.subject,
            对象=r.target,
            启用=r.activation,
            披露=r.disclosure,
            所知=[
                (x.person, x.stance, x.at_day)
                for x in inputs.archive.plan.knowledge
                if x.record_id == n
            ],
            权限=[
                (x.remaining, x.delegation) for x in inputs.archive.plan.grants if x.record_id == n
            ],
        )
        if n in inputs.entrance:
            groups[k]["使用范围"] = "限本场复核。仅沿用原起点或原行动前提，不新增公开或知情。"
        if k.startswith("R"):
            groups[k]["本章责任"] = (
                "准备" if n in pos.preparations else "禁令" if n in pos.bans else "交付"
            )
        cited.append((k, inputs.aliases[k]))
    old = plan.db.read(lambda c: evidence(c, plan.store, inputs, boundary.views, parties))
    for i, q in enumerate(old, 1):
        k = f"H{i}"
        cited.append((k, q))
        groups[k] = dict(性质="已锁经历", 章=q.source.local_id)
    if inputs.cue:
        cited.append(("Z1", inputs.cue.pin))
        groups["Z1"] = dict(性质="锁定接缝")
    constraints = {}
    labels = {a.行动.简称: k for k, a in zip(inputs.upstream, pos.actions, strict=True)}
    translated = {f"记录{n}": k for k, n in inputs.records.items() if n in inputs.valid_facts}
    for k, a in zip(inputs.upstream, pos.actions, strict=True):
        if inputs.cue:
            a = inputs.cue.remaining(a)

        def cite(value):
            if value.startswith("结果:"):
                _, label, n = value.split(":")
                check(label in labels, "outside_common")
                return f"结果:{labels[label]}:{n}"
            check(value in translated and translated[value] in groups, "outside_common")
            return translated[value]

        constraints[k] = dict(
            期限=a.最迟核对处,
            执行者=a.执行者,
            对象=a.对象,
            必要结果=[s.model_dump() for s in a.预期结果],
            可改范围=a.可改范围.model_dump(),
            前提=[[dict(引用=cite(d.引用), 条件=d.条件) for d in route] for route in a.前提],
        )
    facts = dict(
        选择范围=dict(章位=pos.chapter, 行动=focus, 可改范围=target.可改范围.model_dump()),
        叙事规模=guidance(inputs.archive.spec, layout=pos.volume.book.layout),
        硬条件=dict(
            已核安排尚未发生=constraints,
            披露上限="仅限已明示的受众、原句和本案确实发生的结果。未知者不能直接获知。",
        ),
        起止=dict(起点=inputs.start, 停止范围=boundary.stops),
        视角=boundary.views,
        处境=dict(
            证据=groups,
            经核主体=[asdict(x) for x in inputs.archive.plan.entities if f"实体{x.id}" in parties],
            必须待证=["未列出的身份、经历和传播不得假定成立。"],
        ),
    )
    return Common(
        action,
        focus,
        boundary,
        facts,
        tuple((*inputs.upstream, *groups)),
        tuple(cited),
        digest([inputs.basis, action, facts, [(k, asdict(q)) for k, q in cited]]),
    )
