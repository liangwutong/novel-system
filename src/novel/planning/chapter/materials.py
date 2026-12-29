"""Build the chapter's material aliases from effective records, never from a future handoff."""

import json
from dataclasses import asdict, dataclass, field

from novel.core.material import AliasTable, RecordRef, Versions
from novel.core.material.model import check
from novel.planning import bounds, ending, scale, volume
from novel.planning.actions.terms import INHERITANCE
from novel.planning.book.materials import digest
from novel.planning.book.materials import read as opening
from novel.planning.comparison import Material, render_action
from novel.planning.joint import bridge
from novel.planning.volume.materials import _directory
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from . import continuation, entrance, history
from .protocol import TIME_CUT, obligations, review_plan


@dataclass(frozen=True)
class Inputs:
    snapshot: Versions
    position: volume.Position
    archive: object
    closing: object
    upstream: dict
    records: dict
    aliases: dict
    valid_facts: set
    start: tuple
    rows: tuple
    spans: tuple
    placements: tuple
    basis: str
    cue: continuation.Cue | None = None
    pace: dict | None = None
    entrance: dict = field(default_factory=dict)

    @property
    def parent(self):
        return self.position.task

    @property
    def final(self):
        return self.closing is not None and self.closing.decision == "准备终章"


def read(c, b, store):
    head = graph.head(c, b)
    check(head, "actual_handoff_required")
    position = volume.next_chapter(c, head, graph.next_chapter(c, b))
    closing = ending.approval(c, head, position) if position.ending else None
    if position.ending:
        check(
            closing
            and closing.chapter == position.chapter
            and closing.decision in ("继续普通章", "进入收束", "准备终章"),
            "missing_closing",
        )
        if closing.decision == "准备终章":
            check(
                closing.requirements == position.requirements
                and closing.duties == obligations(position.actions),
                "stale_closing",
            )
    archive = opening(c, b, store)
    previous = position.volume
    start = previous.proposal.真实起点
    cue = None
    if head.last_chapter:
        v = previous.book.proposal.分卷草案[previous.index - 1]
        crossing = position.chapter == v.首章
        check(
            not position.rebuild
            and not position.boundary
            and v.首章 <= position.chapter <= v.末章
            and start.来源 == ("交接" if crossing else "末场")
            and (crossing or position.start_receipt == start.收据),
            "continuation_scope",
        )
        cue = continuation.read(
            c, store, head, position.start_receipt, actions=position.actions, planning=True
        )
        if crossing:
            check(
                start.依据记录 == [head.last_chapter] and start.依据原句 == [cue.tail[-1].quote],
                "wrong_handoff",
            )
    else:
        check(
            position.start_receipt == start.收据 == archive.plan.receipt and start.来源 == "开篇",
            "missing_origin",
        )
    required = set(position.requirements + position.preparations + position.bans)
    facts = {
        n
        for n, r in archive.records.items()
        if r.state == "已核"
        and r.kind in ("事实", "事件", "关系", "行使")
        and r.activation in ("未说明", "无", "无条件")
        and r.chapter in (None, 0, 1)
        and (r.story in ("未说明", "开篇前", "开篇", "开场") or r.day in (0, 1))
    }
    if cue:
        facts = {
            n
            for n in facts
            if archive.records[n].action not in ("持有", "所有") or n in cue.holdings
        }
    screened = {}
    if not cue and not position.rebuild and not position.boundary:
        # Never change the packet or the record aliases of a previously enrolled round.
        first = c.execute(
            "SELECT scope FROM chapter_plan_steps WHERE book_id=? AND parent=? AND step=1",
            (b, position.task),
        ).fetchone()
        if not first or json.loads(first[0]).get("entrance"):
            screened = entrance.candidates(archive, position)
    material_ids = (
        sorted(facts)
        if cue
        else list(dict.fromkeys((*start.依据记录, *sorted(facts | screened.keys()))))
    )
    records = {f"M{i}": n for i, n in enumerate(material_ids, 1)}
    records.update({f"R{i}": n for i, n in enumerate(sorted(required), 1)})
    aliases = {k: archive.proof[n][0] for k, n in records.items()}
    initial = [("Z1", cue.pin.quote)] if cue else []
    for n, line in () if cue else zip(start.依据记录, start.依据原句, strict=True):
        key = f"M{material_ids.index(n) + 1}"
        refs = [q for q in archive.proof[n] if q.quote == line]
        check(refs, "missing_origin")
        aliases[key] = refs[0]
        initial.append((key, line))
    if not initial:
        initial.append(("拟议", previous.book.proposal.分卷草案[previous.index - 1].起点))
    labels = {a.行动.简称: i for i, a in previous.graph.actions.items()}
    check(all(x.行动.简称 in labels for x in position.actions), "missing_action_alias")
    upstream = {f"A{i}": labels[x.行动.简称] for i, x in enumerate(position.actions, 1)}
    # Link the chapter's obligations to the actual P03 label, not to the book's earlier name.
    named = {
        n: m.行动
        for m in previous.proposal.近期行动[0].承接
        for d in previous.duties
        if m.责任号 == d.id
        for n in d.requirements
    }
    rows = tuple(
        x.model_copy(update={"行动": named.get(x.要求号, "无")})
        for x in previous.book.proposal.要求落实表
        if x.要求号 in required
    )
    check({r.要求号 for r in rows} == required, "missing_requirement")
    trial_record = c.execute(
        "SELECT trial FROM volume_adoptions WHERE book_id=? AND version=?",
        (b, previous.graph.version),
    ).fetchone()[0]
    windows = json.loads(trial_record)["章位"]
    spans = tuple(
        bounds.Span(int(k), 0, v["low"], v["high"], "卷内可行区间") for k, v in windows.items()
    )
    labels = {a.行动.简称: i for i, a in previous.book.graph.actions.items()}
    placements = tuple(
        (x.要求号, labels[x.行动]) for x in previous.book.proposal.要求落实表 if x.行动 != "无"
    )
    basis = digest(
        [
            archive.basis,
            previous.receipt,
            previous.graph.digest,
            previous.proposal.model_dump(),
            position.start_receipt,
            closing.digest if closing else None,
            records,
            upstream,
            windows,
            asdict(head),
        ]
    )
    if cue:
        basis = digest([basis, asdict(cue.pin), cue.viewpoint, cue.locked, cue.actual])
        if cue.proved:
            basis = digest([basis, [o.summary() for o in cue.proved]])
        if cue.brief:
            basis = digest([basis, [asdict(b) for b in cue.brief]])
        if cue.history:
            basis = digest([basis, [(label, asdict(q)) for label, q in cue.history]])
    pace = (
        history.pressure(
            previous, cue.locked, actual=cue.actual, fixed=archive.spec["chapters"] is not None
        )
        if cue
        else None
    )
    if pace:
        basis = digest([basis, pace])
    if screened and not first:
        # An existing two-proposal round may predate the first filed chapter step.
        prior = c.execute(
            "SELECT basis FROM proposal_rounds WHERE book_id=? AND parent=?",
            (b, position.task),
        ).fetchone()
        if prior and prior[0] == basis:
            screened = {}
    if screened:
        basis = digest([basis, sorted(screened)])
    if position.boundary:
        basis = digest([basis, position.task, position.boundary])
    if position.rebuild:
        basis = digest([basis, position.task, asdict(position.rebuild)])
    return Inputs(
        head,
        position,
        archive,
        closing,
        upstream,
        records,
        aliases,
        facts,
        tuple(initial),
        rows,
        spans,
        placements,
        basis,
        cue,
        pace,
        screened,
    )


def trial(inputs, *, prepare=False):
    parent = inputs.position.volume.book
    compute = bounds.prepare if prepare else bridge.solve
    return compute(
        parent.graph,
        parent.layout,
        spans=inputs.spans,
        placements=inputs.placements,
        snapshot=inputs.snapshot,
        locked=inputs.cue.locked if inputs.cue else (),
        last_receipt=inputs.position.start_receipt,
        actual=inputs.cue.actual if inputs.cue else (),
        absent=tuple(i for i in parent.graph.actions if i not in dict(inputs.cue.actual))
        if inputs.cue
        else (),
        scope=f"第{inputs.position.chapter}章",
    )


def _directory_inputs(inputs):
    """Only expose this chapter's local aliases. An R number need not equal its record ID."""
    names = {}
    facts = []
    required = {}
    for key, n in inputs.records.items():
        if n in inputs.position.requirements:
            required[f"要求{n}"] = key
        if n in inputs.valid_facts:
            facts.append(key)
        record = inputs.archive.records[n]
        if record.state in ("已替代", "待证"):
            continue
        for entity, label in ((record.subject, record.name), (record.target, record.content)):
            if entity and label != "未说明" and label in inputs.aliases[key].quote:
                names.setdefault(f"实体{entity}", set()).add(label)
    return dict(
        实体称谓={k: sorted(v) for k, v in names.items()},
        已核前提号=facts,
        行动必引依据={
            a: [a, *(required[k] for k in action.依据 if k in required)]
            for a, action in zip(inputs.upstream, inputs.position.actions, strict=True)
        },
    )


def blocks(inputs, scope, turns, task):
    b = inputs.snapshot.book_id
    pos = inputs.position
    v = pos.volume
    p = v.proposal
    checking = scope["mode"] == "chapter"
    indexed = scope.get("chapter_index")
    source = RecordRef(b, "分卷计划", v.index, v.graph.version)

    def data(slot, value):
        return Block(slot, canonical(value), source, scope="private")

    yield data(
        "范围" if checking else "章位",
        dict(
            章号=pos.chapter,
            卷号=v.index,
            卷版=v.graph.version,
            模式=scope["mode"],
            作品规模=scale.guidance(
                inputs.archive.narrative, stage="审校" if checking else "规划", layout=v.book.layout
            ),
            本卷经历=v.book.proposal.分卷草案[v.index - 1].经历,
            章节初估=pos.length.low,
        ),
    )
    state = dict(开篇=inputs.start, 收据=pos.start_receipt, 开场安排="拟议起点不视为已发生")
    if inputs.cue:
        state = dict(
            收据=pos.start_receipt,
            起点=inputs.start,
            前章末场视角=inputs.cue.viewpoint,
            已由本收据核准的前提=tuple(o.summary() for o in inputs.cue.proved),
            限制=(
                ("终章只排一场。" if inputs.final else "按需要分场，后场按本场视角承接实际前场。")
                + "起点原句只填 Z1，只有首场候选材料号含 Z1。可接对白、转场、跳时或换线换视角。另起现场须列本场可用材料，不能沿用上一人的私知。"
                "Z1 是规划定位，不要求正文照抄，也不能作前提或新消息。单场可交待决项，合场前先解决。"
            ),
        )
        if p.真实起点.来源 == "交接":
            state["前卷交接收据"] = p.真实起点.收据
            state["限定"] = (
                "交接供规划，开篇与交接状态有别。仅可用既定 Z1 接续，不把前卷私有安排直接交给主笔。"
            )
        if inputs.pace:
            state["进度"] = inputs.pace
        if inputs.cue.history:
            slot = "前态" if checking else "前情"
            yield data(
                slot,
                dict(
                    回读="只供对照，不能充作新前提或角色所知。未完不算完成。比较主导者、条件、关系和后果，决定是否保留重复或调整可改的办法。"
                ),
            )
            for label, q in inputs.cue.history:
                yield data(
                    slot, dict(章=q.source.local_id, 段=q.spans[0].paragraph, 回读原因=label)
                )
                if q != inputs.cue.tail[-1]:
                    yield Block(slot, q.quote, q, scope="private", cutoff=q.source.local_id)
        yield Block(
            "前态" if checking else "前情",
            inputs.cue.tail[-1].quote,
            inputs.cue.tail[-1],
            scope="private",
            cutoff=pos.chapter - 1,
        )
    if not checking:
        if indexed:
            state["起点原句"] = [dict(材料号=k, 原句=text) for k, text in inputs.start]
        yield data("起点", state)
    call = f"chapter_{task}"
    aliases = AliasTable(call, tuple(inputs.aliases.items()))
    for key, record in inputs.records.items():
        q = aliases.resolve(call, key)
        r = inputs.archive.records[record]
        yield data(
            "委托",
            dict(
                号=key,
                记录号=record,
                性质=r.kind,
                公开条件=r.disclosure,
                启用=r.activation,
                时点=r.story,
            ),
        )
        yield Block("委托", q.quote, q, scope="private")
    if not inputs.records:
        yield data("委托", dict(起点=inputs.start))
    if scope.get("read"):
        for n in scope["read"]:
            for posno in inputs.archive.paragraphs(n):
                original = inputs.archive.rows[posno].citation
                if original:
                    yield Block("委托", original.quote, original, scope="private")
    if preference := inputs.archive.spec.get("viewpoint"):
        yield data(
            "委托",
            dict(
                叙述要求=preference,
                适用范围="按委托选本章各场视角，切换限于获准场次，各人仅沿用自己的所知。",
            ),
        )
    if inputs.entrance:
        yield data(
            "委托",
            dict(
                限本场复核=[
                    dict(
                        号=k,
                        性质=inputs.archive.records[n].category,
                        同句必须同核=[
                            m for m, v in inputs.records.items() if v in inputs.entrance[n]
                        ],
                        场合=[m.occasion for m in inputs.archive.plan.mentions if m.record_id == n],
                    )
                    for k, n in inputs.records.items()
                    if n in inputs.entrance
                ],
                边界="逐句核对开场原文。限本场复核号仅可按首卷已定起点和相应行动前提提请核验，"
                "没有自动公开。材料段号仅是位置。区分时间背景、已发生的前史与尚未满足的生效条件。"
                "逐场核人在何处、何时可见、视角所知及私有披露。未来事实、身份秘密或尚无依据不能使用。"
                "不新增人物知情，不能把这些号填入新消息。",
            ),
        )
    local = {
        f"记录{n}": alias
        for alias, n in inputs.records.items()
        if n in inputs.valid_facts or n in inputs.entrance
    }
    prior = {}
    for key, a in zip(inputs.upstream, pos.actions, strict=True):
        item = a.model_dump(exclude={"依据"})
        # An expired holding removes its whole route, not its co-requisites.
        paths = item["前提"]
        item["前提"] = [
            route
            for route in paths
            if all(t["引用"] in local or t["引用"].startswith("结果:") for t in route)
        ]
        check(not paths or item["前提"], "unproved_premise")
        for route in item["前提"]:
            for link in route:
                cite = link["引用"]
                link["引用"] = local.get(cite, cite)
        prior[key] = item
    boundary = dict(
        分卷行动=prior if checking else tuple(prior),
        承接条件=INHERITANCE,
        时序=(
            f"倒叙、入梦、梦醒或换线时，若不能直接继承前场状态，须另分一场，停点以“{TIME_CUT}”开头，"
            "接着交代本场所处时段和可见的停点。跨章也同样处理。本场独立列明可用的材料。"
            "核对是否把另一时段才有的经历、消息或物件带入本场。正常连续叙述不用此前缀。"
        ),
        要求号及落点=[x.model_dump() for x in inputs.rows],
        准备=pos.preparations,
        交付=pos.requirements,
        禁令=pos.bans,
        收束决定=inputs.closing.decision if inputs.closing else "普通章",
    )
    focus = {"定界": pos.boundary} if pos.boundary else {}
    if inputs.cue:
        focus["续写"] = state
    if pos.rebuild:
        choices = {f"委托{n}": k for k, n in inputs.records.items() if k.startswith("R")}
        for i, action in enumerate(pos.actions, 1):
            for j, result in enumerate(action.预期结果, 1):
                choices[f"行动{i}结果{j}"] = f"A{i} 第{j}项：{result.完成标准}"
        check(all(key in choices for key in pos.rebuild.targets), "invalid_rebuild_target")
        focus["重编"] = dict(
            连续未解=[choices[key] for key in pos.rebuild.targets],
            范围="仅重编本章。以上责任曾连续未能落实。重核场内的执行、交付及证据，不能降低标准。前稿不算已发生。",
        )
    if indexed:
        focus.update(_directory_inputs(inputs))
    if checking:
        proposal = turns[scope["source"] - 1]
        yield data("意图", [i.note.model_dump() for i in inputs.archive.plan.intent.items])
        yield data(
            "前态",
            dict(
                起点=state,
                已核主体=[asdict(i) for i in inputs.archive.plan.entities],
                已知=[asdict(i) for i in inputs.archive.plan.knowledge],
                权限=[asdict(i) for i in inputs.archive.plan.grants],
                披露=[d.model_dump() for d in p.私有披露安排],
            ),
        )
        yield Block(
            "候选",
            canonical(proposal.value.model_dump()),
            RecordRef(b, "章方案轮", scope["source"], inputs.parent),
            scope="proposal",
        )
        yield data("修改边界", boundary | focus)
        yield data("依赖试算", proposal.decision["trial"])
        if indexed:
            yield Block(
                "待决项核验别号",
                canonical(
                    dict(
                        本章核对清单=_directory(review_plan(inputs, proposal.value)),
                        **(
                            {
                                "开场逐句复核": "清单中关于限本场原句的待决项须分别核实。已核身份、时间和场合完全适用、"
                                "原句中没有尚未满足的条件且可在指定视角本场叙述整句，才判已解决。依据或待写位置只填对应M号，"
                                "理由逐字引完整原句，说明相对时间为何已成立、为何本场可叙。原段坐标不是披露时间。"
                                "遇隐情、未到期、场合不符或依据不足，判硬缺口，退回对应行动。"
                            }
                            if inputs.entrance
                            else {}
                        ),
                        **(
                            {
                                "失效前提逐项核实": "计划落点为后续保留事项N的待决项，原句是P07标记的风险。逐条对照当前前情、卷案和章案，"
                                "查遍每个行动的所有预期结果和末场停点，不能只看中途的成功。区分已经失效、执行本章即失效和将来可能使该项结束的条件。前两者或无法排除冲突时判硬缺口，"
                                "列受影响行动，提出最小改处。仅将来可能且本章结束时仍成立，才判已解决；该类项依据或待写位置"
                                "只填对应A号，理由逐字引用该行动一项完整完成标准并解释为何尚未失效。不能称计划已实际发生。"
                            }
                            if proposal.value.reservations()
                            else {}
                        ),
                        填表=f"逐行保留类别、编号、原句和计划落点，独立核验。处理范围的适用范围填第{pos.chapter}章。"
                        "要求按正式号，准备与禁令同样列入，不把准备算作兑现。行动按章案序，待决项按场内出现顺序贯穿全章，各自从1编号。"
                        "要求和行动判成立、缺口、待查或互斥，后三者在处理范围列全对应编号。待查事项填记录号。"
                        + ("普通执笔" if proposal.value.reservations() else "")
                        + "待决项判可选、已解决、无效或硬缺口。已解决须在依据或待写位置只填本场M或R号，理由附该原句。"
                        "核查前提、场合、见证者及边界。允许临场发挥，不把可选行动当硬要求。可采用时处理范围内四项列表均为空。",
                    )
                ),
                RecordRef(b, "章方案轮", scope["source"], inputs.parent),
                scope="proposal",
            )
            return
        yield data(
            "待决项核验别号",
            dict(
                清单=[
                    dict(核验别号=k, 场序=i, 项序=j, 问题=q.问题)
                    for k, (i, j, q) in enumerate(proposal.value.questions(), 1)
                ],
                交付=f"逐题以核验别号为编号，计划落点填第N场，原句为问题。已解决必须列本场材料号，理由附该材料原句。要求照要求号及落点表核验。行动按顺序从1编号，原句和计划落点取描述与简称。处理范围的适用范围填第{pos.chapter}章。可采用时处理范围内四项列表均须为空。",
            ),
        )
        return
    if inputs.entrance:
        focus["本场取证"] = (
            "首场列齐起点号。行动前提可择一时，保留至少一条完整路径，组内条件不得拆开拼凑。"
            "把本场采用路径的材料号列在执行场候选中，未用路径的限本场复核号不要带入。"
            "同句号一并列入。仅在原文表明当时已成立且该视角可叙时提请。独立复核由程序逐场发起，不另填执笔待决项。"
        )
    if scope.get("later_hint"):
        focus["后续保留事项"] = (
            "失效前提只上报现已不成立或按本章行动必然被破坏的依赖，不能隐瞒实际冲突。"
            "若只是将来可能的风险、待写项完成的条件或正常的故事走向，写在影响里，失效前提填无。"
        )
    yield data("卷计划", dict(卷目标=p.本卷问题与各方选择.model_dump(), 行动=prior))
    yield data(
        "前情",
        dict(
            已核记录=[
                dict(号=k, 主体=r.subject, 对象=r.target, 说明=r.content)
                for k, n in inputs.records.items()
                if (r := inputs.archive.records[n]).id in inputs.valid_facts
            ]
        ),
    )
    yield data(
        "称谓与所知",
        dict(
            称谓=[asdict(m) for m in inputs.archive.plan.mentions],
            权限=[asdict(x) for x in inputs.archive.plan.grants],
            所知=[asdict(k) for k in inputs.archive.plan.knowledge],
            披露=[d.model_dump() for d in p.私有披露安排],
        ),
    )
    if inputs.cue:
        yield from inputs.cue.brief
    yield data("期限", boundary)
    if indexed:
        focus["填表"] = (
            "起点原句照录给出的同名列表。实体N是身份，不能用记录号或称谓序号代替。"
            "必要结果及依据按A号顺序一项一行，依据逐行列必引号，按需补已核M号。准备、禁令不作交付依据。"
            "上层允许的办法可细化，保留结果项顺序、受众与固定场合。"
            "每场至少列一个本场材料号。首场带齐实际起点M号，拟议起点不作候选号。"
            "按本场视角选取能证明称谓和前提的可见材料。无A的场次可写互动和转折，停在可见变化处，不必另造必要行动。"
            "具体对白、动作和留白交主笔。可选行动写适用条件。无新增披露或真正待决问题时相应列表填空。"
        )
    yield data(
        "修改范围",
        dict(
            **focus,
            限定="必要行动按卷中顺序，每项依据含其A号和适用R号。保留简称、动作、完成标准及限定。前提只引用本轮已核事实M号或已列的先行结果，R号是要求，不能当作既成事实。每个A号恰归一场。候选材料号取本轮A、M、R号"
            + ("。原行动前提明确列出的限本场复核M号可原样提请核验" if inputs.entrance else "")
            + ("，续章另列Z1" if inputs.cue else "")
            + "。未决题关联本场号。",
        ),
    )
    yield data(
        "后文",
        dict(预期卷末=p.预期卷末.model_dump(), 后续条件=[r.model_dump() for r in p.远期条件]),
    )


def material(candidate, inputs):
    p = candidate.proposal
    lines = [p.当章作用, *(r.原句 for r in p.起点原句)]
    lines.extend(render_action(a) for a in p.actions())
    lines.extend(x.选择 + "。" + x.适用条件 for x in p.可选行动)
    lines.extend(x.待写项 + "。" + x.影响 + "。" + x.失效前提 for x in p.后续保留事项)
    for scene in p.场次与候选材料编号:
        lines.append(scene.视角 + "。" + scene.停点)
        lines.extend(m.可说范围 for m in scene.新消息)
        lines.extend(q.问题 + "。" + q.影响 for q in scene.执笔待决项)
    return Material(
        inputs.snapshot.book_id,
        inputs.snapshot,
        f"第{inputs.position.chapter}章",
        candidate.graph.version,
        candidate.digest,
        "\n".join(" ".join(x.splitlines()) for x in lines),
        p.actions(),
        tuple(q.quote for q in inputs.aliases.values()),
    )
