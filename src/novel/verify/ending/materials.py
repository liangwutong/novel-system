"""E07. Bind the last approved plan to this candidate's corrected evidence, never V02's verdict."""

from dataclasses import dataclass, replace

from novel.core.length import count
from novel.core.material import Citation, RecordRef, Span
from novel.core.material.model import check
from novel.memory import opening, transfer
from novel.planning import actions, chapter, ending, scale
from novel.planning.ending.protocol import duties
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.verify import extract

from .protocol import guide


@dataclass(frozen=True, repr=False)
class Prior:
    chapter: int
    receipt: str
    labels: tuple[str, ...]
    rows: tuple[extract.Located, ...]
    days: tuple[int | None, ...]
    names: dict[str, tuple[str, ...]]


@dataclass(frozen=True, repr=False)
class Requirement:
    id: int
    quotes: tuple[str, ...]
    record: opening.Record
    duties: tuple[str, ...]
    window: tuple[int, int]
    keys: tuple[str, ...]
    actions: tuple[tuple[actions.Action, actions.Result], ...]
    prior: Prior | None = None


@dataclass(frozen=True, repr=False)
class Packet:
    blocks: tuple[Block, ...]
    moment: int
    viewpoint: str
    aggregate: extract.Aggregate
    permit: ending.Permit
    plan: chapter.Adopted
    requirements: dict[int, Requirement]
    own: dict[str, tuple[actions.Action, actions.Result]]
    sources: dict[str, dict[int, str]]
    origins: dict[str, Citation]
    coverage: dict[int, Span]
    changes: dict[int, extract.Located]
    basis: transfer.Basis
    obligations: dict[int, transfer.Duty]
    balances: dict[int, int]
    credits: tuple[transfer.Credit, ...]
    moments: dict[int, int]


def _prefix(c, store, snapshot, plan, origins, sources):
    if not snapshot.last_chapter:
        return {}, 0
    from novel.memory import continuity

    chain = continuity.read(c, store, snapshot, receipt=plan.start_receipt)
    check(not chain.last.terminal and not chain.projection.disputes, "unresolved_terminal_history")
    fulfilled = ending.fulfilled(c, store, snapshot, plan.position, chain=chain)
    # Each proposed name belongs to its original chapter, not to a later namesake.
    issued = {
        (n, i): key
        for n, i, key in c.execute(
            "SELECT chapter,entity_id,proposal FROM chapter_entities WHERE book_id=? AND chapter IS NOT NULL",
            (snapshot.book_id,),
        )
    }
    supporting = {}
    for d in chain.duties:
        if d.status != "fulfilled":
            continue
        n = d.requirement
        names = {}
        for event in d.evidence:
            for party in event.parties:
                if party.entity:
                    key = issued.get((d.chapter, party.entity), f"实体{party.entity}")
                    names.setdefault(party.name, set()).add(key)
        labels = []
        for j, q in enumerate(fulfilled[n], 1):
            label = f"已锁{n}证{j}"
            labels.append(label)
            origins[label] = q
            sources[label] = {q.spans[0].paragraph: q.quote}
        supporting[n] = Prior(
            d.chapter,
            chain.frames[d.chapter - 1].receipt,
            tuple(labels),
            tuple(e.row for e in d.evidence),
            tuple(e.moment for e in d.evidence),
            {k: tuple(sorted(ids)) for k, ids in names.items()},
        )
    return supporting, sum(f.request.payload["proof"]["words"][f.chapter - 1] for f in chain.frames)


def _requirements(plan, permit, records, quote, supporting):
    # D09 identifies the result, D10 identifies the local action. D12 preserves result order.
    volume = plan.position.volume
    names = {m.责任号: m.行动 for m in volume.proposal.近期行动[0].承接}
    by_name = {a.行动.简称: i for i, a in plan.graph.actions.items()}
    mapped = {
        n: by_name[names[d.id]]
        for d in volume.duties
        if d.kind == "承接" and d.id in names
        for n in d.requirements
    }
    rows = {r.要求号: r for r in volume.book.proposal.要求落实表}
    numbers = permit.requirements + plan.position.bans + tuple(supporting)
    upper = {a.行动.简称: a for a in volume.book.graph.actions.values()}
    check(rows.keys() == set(numbers) and len(rows) == len(numbers), "missing_terminal_requirement")
    out = {}
    for n in numbers:
        r, row = records[n], rows[n]
        prior = supporting.get(n)
        position = prior.chapter if prior else permit.chapter
        check(row.起章 <= position <= row.止章, "outside_terminal_window")
        keys = terms = pairs = ()
        if r.kind != "禁令":
            i, j = mapped.get(n), row.结果项
            a = upper.get(row.行动) if prior else plan.graph.actions.get(i)
            check(a and 1 <= j <= len(a.预期结果), "missing_terminal_action")
            result = a.预期结果[j - 1]
            keys = (f"前章要求{n}结果{j}" if prior else f"行动{i}结果{j}",)
            terms = (a.行动.简称 + "｜" + result.完成标准,)
            pairs = ((a, result),)
        out[n] = Requirement(
            n, quote(n, "委托"), r, terms, (row.起章, row.止章), keys, pairs, prior
        )
    return out


def prepare(c, store, snapshot, plan, permit, aggregate) -> Packet:
    """Read the active permit in the same transaction used to read the plan and evidence."""
    supplied, permit = permit, ending.active(c, snapshot, plan.permit)
    doc = aggregate.candidate
    vol = plan.position.volume
    layout = vol.book.layout
    check(
        vol.index == len(layout.ends)
        and doc.chapter
        == plan.chapter
        == permit.chapter
        == snapshot.last_chapter + 1
        == layout.ends[-1]
        and doc.manifest["scene"] == 1
        and doc.version.text.source.owner_id == snapshot.book_id
        and doc.parent == plan.task
        and doc.branch == plan.branch
        and doc.manifest["plan"] == plan.receipt,
        "wrong_terminal_candidate",
    )
    check(
        (supplied is None or supplied == permit)
        and (permit.volume, permit.version, permit.start_receipt)
        == (vol.graph.version, plan.version, plan.start_receipt)
        and permit.requirements == plan.position.requirements
        and permit.duties == duties(plan.graph.actions.values()),
        "wrong_terminal_permit",
    )
    doc.version.text.verify(doc.text.encode())
    chars = count(doc.text)
    check(chars == doc.chars, "wrong_terminal_length")
    groups = ()
    scope = {}
    if "segments" in doc.manifest:
        from novel.verify import coverage as scenes

        groups = scenes.groups(c, store, snapshot, doc)
        check(
            groups[-1].unit.last == len(plan.proposal.场次与候选材料编号),
            "wrong_terminal_candidate",
        )
        viewpoint = groups[0].viewpoint if len({g.viewpoint for g in groups}) == 1 else "分场"
        # The request ceiling is not the day of every event.
        moment = max(g.moment for g in groups)
        scope["分场"] = [
            dict(
                起场=g.unit.first,
                止场=g.unit.last,
                起段=g.first,
                止段=g.last,
                视角=g.viewpoint,
                时点=g.moment or "未明",
            )
            for g in groups
        ]
    else:
        check(len(plan.proposal.场次与候选材料编号) == 1, "wrong_terminal_candidate")
        call = doc.manifest["calls"][0]
        viewpoint, moment = call["viewpoint"], call["moment"]
    moments = {n: g.moment for g in groups for n in range(g.first, g.last + 1)}
    view = transfer.trial(c, store, snapshot, plan, aggregate, groups=groups)
    basis = view.basis
    balances = {n: view.balance(n) for n in view.obligations}
    changes = dict(enumerate(aggregate.changes, 1))
    ordinal = {x.key: n for n, x in changes.items()}
    coverage = dict(enumerate(aggregate.coverage, 1))
    records = {r.id: r for r in plan.graph.memory.records}
    blocks = []
    ref = RecordRef(snapshot.book_id, "候选", doc.writer, doc.revision)
    sources = {"本稿": {}}
    origins, versions, labels = {}, {}, {}

    def add(slot, data):
        blocks.append(
            Block(
                slot,
                data if isinstance(data, str) else canonical(data),
                ref,
                "private",
                moment=moment,
            )
        )

    def quote(n, prefix):
        used = []
        for q in opening.evidence(c, store, snapshot, n, versions=versions):
            label = labels.setdefault((prefix, q), prefix + str(len(origins) + 1))
            origins[label] = q
            if label not in used:
                used.append(label)
            sources[label] = {q.spans[0].paragraph: q.quote}
        return tuple(used)

    supporting, prefix_words = _prefix(c, store, snapshot, plan, origins, sources)
    required = _requirements(plan, permit, records, quote, supporting)
    assigned = {key for item in required.values() for key in item.keys}
    results = {
        f"行动{i}结果{j}": (a, r)
        for i, a in plan.graph.actions.items()
        for j, r in enumerate(a.预期结果, 1)
    }
    own = {k: pair for k, pair in results.items() if k not in assigned}
    add(
        "终章许可",
        dict(
            许可号=permit.digest,
            卷=vol.index,
            章=doc.chapter,
            章计划版=plan.version,
            许可要求=permit.requirements,
            禁止事项=plan.position.bans,
            自拟责任号=tuple(own),
            视角=viewpoint,
            时点="以结果原句所在场为准" if groups else moment or "未明",
            **scope,
            仅作核对的计划=[
                dict(
                    责任号=key,
                    行动=a.行动.简称,
                    执行者=a.执行者,
                    动作=r.动作,
                    对象=r.对象,
                    接收者=r.受众,
                    场合=r.场合,
                    完成标准=r.完成标准,
                    前提择一=[[p.model_dump() for p in group] for group in a.前提],
                )
                for key, (a, r) in results.items()
            ],
        ),
    )
    add("委托", guide())
    if supporting:
        add(
            "委托",
            "前章要求按原责任号和对象核实。逐项依所列顺序照录已锁证据的章号、材料别号、段号和完整引句，"
            "变化序号填空列表，证句号指本项引句。已锁事件只核其原章兑现位置和结果，本稿无需重演。"
            "本稿变化不能替前文履约，定点修订仅限本稿。",
        )
    add(
        "委托",
        dict(
            目录=[
                dict(
                    要求号=x.id,
                    类别=x.record.kind,
                    委托=x.quotes,
                    责任号=x.keys,
                    指定结果=x.duties,
                    起章=x.window[0],
                    止章=x.window[1],
                    章位原话=x.record.position,
                    故事时点=x.record.story,
                    条件=x.record.activation,
                    公开范围=x.record.disclosure,
                )
                for x in required.values()
            ]
        ),
    )
    before = {n: quote(n, "前态") for name, n in plan.records.items() if name.startswith("M")}
    promises = {
        n: quote(n, "承诺")
        for n, r in records.items()
        if r.kind == "承诺" and n not in required and r.state not in ("待证", "已替代")
    }
    for (prefix, q), label in labels.items():
        (s,) = q.spans
        slot = "兑现证据" if prefix == "前态" else prefix
        add(slot, f"{label} 第{s.paragraph}段 [{s.start},{s.end})")
        blocks.append(Block(slot, q.quote, q, "private", moment=moment))
    for n, old in supporting.items():
        item = required[n]
        ((a, r),) = item.actions
        add(
            "兑现证据",
            dict(
                前章要求=n,
                责任号=item.keys[0],
                章号=old.chapter,
                执行者=a.执行者,
                对象=r.对象,
                接收者=r.受众,
                动作=r.动作,
                完成标准=r.完成标准,
                已核时点=[x.item.时点 for x in old.rows],
                发生日=old.days,
            ),
        )
        for label in old.labels:
            q = origins[label]
            add("兑现证据", f"{label} 第{old.chapter}章第{q.spans[0].paragraph}段")
            blocks.append(Block("兑现证据", q.quote, q, "private", moment=moment))
    add(
        "兑现证据",
        dict(
            前态原句=before,
            原称与身份=basis.aliases,
            交接=[
                dict(
                    要求号=n,
                    交方=d.giver,
                    收方=d.recipient,
                    物件=d.asset,
                    版别=d.edition,
                    应交=d.quantity,
                    期限章=d.due,
                    见证=d.witnesses,
                    尚欠=balances[n],
                    接收=[
                        dict(份数=x.amount, 变化序号=[ordinal[e.key] for e in x.events])
                        for x in view.credits
                        if x.duty == n
                    ],
                )
                for n, d in view.obligations.items()
            ],
            需据原文核对=basis.unclassified,
            责任段=[dict(号=n, 段=s.paragraph, 起=s.start, 止=s.end) for n, s in coverage.items()],
            坐标="含起不含止，责任段号与原段号分开。",
            变化=[dict(序号=n, 内容=x.item.model_dump()) for n, x in changes.items()],
            待辨=[x.item.model_dump() for x in aggregate.doubts],
        ),
    )
    add(
        "承诺",
        dict(
            委托中的承诺=promises,
            本稿约定变化序号=[n for n, v in changes.items() if v.item.种类 == "约定"],
            未竟事项=[x.item.model_dump() for x in aggregate.unfinished],
            核查="只按正文认定履行。愿望、约定及许可中的计划不作完成凭据。",
        ),
    )
    for p in doc.version.paragraphs:
        line = doc.text[p.start : p.end]
        sources["本稿"][p.number] = line
        add("终章候选", f"本稿第{p.number}段" + ("" if line.strip() else "（空段）"))
        if line.strip():
            q = doc.version.excerpt(p.number, 0, p.number, len(line))
            blocks.append(
                Block("终章候选", q.quote, q, "draft", moment=moments.get(p.number, moment))
            )
    add(
        "实际规模",
        dict(
            已锁章数=snapshot.last_chapter,
            含候选卷数=vol.index,
            含候选章数=doc.chapter,
            正文字数=prefix_words + chars,
            核验口径=scale.guidance(
                scale.read_spec(c, snapshot.book_id), stage="终局核验", layout=layout
            ),
        ),
    )
    return Packet(
        tuple(blocks),
        moment,
        viewpoint,
        aggregate,
        permit,
        plan,
        required,
        own,
        sources,
        origins,
        coverage,
        changes,
        basis,
        view.obligations,
        balances,
        tuple(view.credits),
        moments,
    )


def focused(packet: Packet, numbers) -> Packet:
    """Repeat only the requested spans and their immediate context from the same edition."""
    ids = tuple(numbers)
    check(
        ids
        and all(type(n) is int and n in packet.coverage for n in ids)
        and ids == tuple(sorted(set(ids))),
        "wrong_lookup",
    )
    doc = packet.aggregate.candidate
    doc.version.text.verify(doc.text.encode())
    selected = [packet.coverage[n] for n in ids]
    main = {s.paragraph for s in selected}
    near = {i for n in main for i in (n - 1, n + 1)} - main
    for p in doc.version.paragraphs:
        if p.number in near:
            selected.append(Span(p.number, 0, p.end - p.start))
    ref = RecordRef(packet.basis.book, "候选", doc.writer, doc.revision)
    extra = []

    def add(text, source=ref):
        scope = "private" if source is ref else "draft"
        day = (
            packet.moment
            if source is ref
            else packet.moments.get(source.spans[-1].paragraph, packet.moment)
        )
        extra.append(Block("兑现证据", text, source, scope, moment=day))

    add(f"重读本稿责任段{list(ids)}，相邻原段只供核对语境。重按原目录逐项裁定。")
    for s in sorted(selected, key=lambda v: (v.paragraph, v.start)):
        role = "重点" if s.paragraph in main else "相邻"
        add(f"{role} 本稿第{s.paragraph}段 [{s.start},{s.end})")
        if s.end > s.start:
            q = doc.version.excerpt(s.paragraph, s.start, s.paragraph, s.end)
            if q.quote.strip():
                add(q.quote, q)
    split = next(i for i, b in enumerate(packet.blocks) if b.slot == "承诺")
    return replace(packet, blocks=(*packet.blocks[:split], *extra, *packet.blocks[split:]))
