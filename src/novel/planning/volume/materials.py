"""Build P03 and P02 inputs from the adopted plan, not the expected volume ending."""

import json
from dataclasses import asdict, dataclass, field

from novel.core.material import RecordRef, Versions
from novel.core.material.model import check
from novel.core.rights import Window
from novel.learning.receipts import _sources
from novel.planning import book, bounds
from novel.planning.actions.terms import INHERITANCE
from novel.planning.book.materials import digest
from novel.planning.book.materials import read as opening
from novel.planning.book.protocol import _anchors
from novel.planning.book.protocol import trial as verify_upper
from novel.planning.comparison import Material, render_action
from novel.planning.scale import guidance
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.workflow import graph

from .constraints import review_plan
from .protocol import duties, local_conditions, window


@dataclass(frozen=True)
class Inputs:
    snapshot: Versions
    book: book.Adopted
    opening: object
    base: bounds.Trial
    index: int
    start: dict
    window: tuple
    required: dict
    rows: tuple
    basis: str
    slide: object = None
    designs: tuple = field(default=(), repr=False)
    pins: tuple = ()
    transition: object = None

    @property
    def parent(self):
        if self.transition:
            return self.transition.parent
        return self.slide.parent if self.slide else self.book.task


def fence(c, b, root, designs, *, waiting=False):
    """Every active final P04 output has to be handed off, never its unused siblings."""
    rows = c.execute(
        """SELECT i.task_id,w.generation FROM dependencies d
        JOIN split_items i ON i.book_id=d.book_id AND i.task_id=d.prerequisite
        LEFT JOIN design_work w ON w.book_id=i.book_id AND w.node=i.task_id AND w.retired IS NULL
        WHERE d.book_id=? AND d.task_id=? AND json_extract(i.work,'$.最终交付')
        ORDER BY i.task_id""",
        (b, root),
    ).fetchall()
    check([row[0] for row in rows] == [h.task for _, h in designs], "missing_design")
    pins = []
    for row, (owner, hand) in zip(rows, designs, strict=True):
        check(owner.s.book == b and owner.s.parent == root, "wrong_design")
        owner.fence(c, hand, waiting=waiting)
        pins.append((hand.task, row[1], hand.digest))
    return tuple(pins)


def check_readings(c, b, packets, receipts):
    """Selected specialty readings must also enter the parent's C08 comparison."""
    available = {
        (s.grant.catalog, s.bounds, q.sha256)
        for r in receipts
        for s, q in zip(r.selections, r.citations, strict=True)
    }
    for packet in packets:
        rows = _sources(c, b, packet)
        check(rows, "missing_design_reading")
        for row in rows:
            proof = json.loads(row["evidence"])
            for extent, sha in zip(proof["windows"], proof["hashes"], strict=True):
                check(
                    (row["version"], Window(**extent), sha) in available, "missing_design_reading"
                )


def _first(c, b, upper, archive):
    check(upper.graph.snapshot == archive.snapshot, "wrong_opening")
    base = verify_upper(upper.proposal, upper.graph, archive)
    old = c.execute(
        "SELECT trial FROM book_plan_adoptions WHERE book_id=? AND version=?",
        (b, upper.graph.version),
    ).fetchone()[0]
    check(
        base.status == "可行" and base.problem.fingerprint == json.loads(old)["摘要"],
        "stale_parent_trial",
    )
    start = {
        n: tuple(q.quote for q in archive.proof[n])
        for n, r in archive.records.items()
        if r.state == "已核"
        and r.kind not in ("说法", "认知")
        and r.chapter in (None, 0, 1)
        and (r.story in ("未说明", "开篇前", "开篇", "开场") or r.day in (0, 1))
    }
    return start, base


def read(c, b, store, *, designs=(), receipts=(), handoff=None):
    head = graph.head(c, b)
    check(head and bool(head.last_chapter) == bool(handoff), "actual_handoff_required")
    upper = book.results(c, head)
    archive = opening(c, b, store)
    transition = None
    if handoff:
        from .transition import resume

        transition, base = resume(c, store, head, upper, archive, handoff)
        parent, index = transition.parent, transition.index
        start = {head.last_chapter: (transition.tail,)}
    else:
        parent, index = upper.task, 1
        start, base = _first(c, b, upper, archive)
    root = graph.current(c, b, parent)
    check(
        root["snapshot_id"] == head.snapshot_id
        and root["acceptance"] == "P03"
        and graph.valid(c, root),
        "stale_book",
    )
    v = upper.proposal.分卷草案[index - 1]
    slots = window(v.首章, v.末章, head.last_chapter)
    required = {d.id: d for d in duties(upper, index, base.schedule.windows)}
    needed = {n for d in required.values() for n in d.requirements}
    rows = tuple(
        x
        for x in upper.proposal.要求落实表
        if x.要求号 in needed or x.行动 == "无" and x.起章 <= v.末章 and x.止章 >= v.首章
    )
    basis = digest(
        [
            archive.basis,
            upper.receipt,
            upper.digest,
            base.problem.fingerprint,
            slots,
            [asdict(d) for d in required.values()],
        ]
    )
    if transition:
        basis = digest([basis, transition.start, transition.status])
    pins = fence(c, b, parent, designs, waiting=True)
    if pins:
        check_readings(c, b, {p for _, h in designs for p in h.readings}, receipts)
        basis = digest([basis, pins])
    return Inputs(
        head,
        upper,
        archive,
        base,
        index,
        start,
        slots,
        required,
        rows,
        basis,
        designs=designs,
        pins=pins,
        transition=transition,
    )


def _directory(plan):
    return [
        dict(类别=kind, 编号=n, 原句=quote, 计划落点=label)
        for (kind, n), (quote, label) in _anchors(plan).items()
    ]


def _basis(inputs):
    parent = inputs.book.graph
    return {
        f"责任{d.id}": [
            *(f"要求{n}" for n in d.requirements),
            *(
                f"上案:{parent.version}:{d.action}:{j}"
                for j, _ in enumerate(parent.actions[d.action].预期结果, 1)
            ),
        ]
        for d in inputs.required.values()
        if d.kind == "承接"
    }


def blocks(inputs, scope, turns):
    b = inputs.snapshot.book_id
    upper = inputs.book
    p = upper.proposal
    archive = inputs.opening
    mode = scope["mode"]
    check_round = mode == "volume"
    indexed = scope.get("volume_index")
    source = RecordRef(b, "全书计划", upper.graph.version, inputs.snapshot.plan)

    def data(slot, item, step=None):
        if step:
            return Block(
                slot,
                canonical(item),
                RecordRef(b, "卷方案轮", step, inputs.parent),
                scope="proposal",
            )
        return Block(slot, canonical(item), source, scope="private")

    v = p.分卷草案[inputs.index - 1]
    yield data(
        "范围",
        dict(
            卷=inputs.index,
            卷界=[v.首章, v.末章],
            细化章位=inputs.window,
            模式=mode,
            全书版本=upper.graph.version,
            全书收据=upper.receipt,
        ),
    )
    owner = [
        dict(
            责任号=d.id,
            类别=d.kind,
            全书行动=d.action,
            章位=[d.low, d.high],
            要求号=d.requirements,
            后卷依赖=d.dependent,
        )
        for d in inputs.required.values()
    ]
    related = {
        str(d.action): upper.graph.actions[d.action].model_dump() for d in inputs.required.values()
    }
    opening = dict(来源="开篇", 收据=archive.plan.receipt, 依据=inputs.start)
    facts = dict(
        实体=[asdict(x) for x in archive.plan.entities],
        记录=[asdict(x) for x in archive.plan.records],
        知情=[asdict(x) for x in archive.plan.knowledge],
        权限=[asdict(x) for x in archive.plan.grants],
    )
    if indexed:
        names = {}
        for r in archive.plan.records:
            if r.subject and r.name != "未说明" and r.state not in ("已替代", "待证"):
                names.setdefault(f"实体{r.subject}", set()).add(r.name)
        facts["实体称谓"] = {key: sorted(values) for key, values in names.items()}
    if t := inputs.transition:
        opening = t.start
        facts = dict(开篇仅作历史=facts, 卷末实证=t.status)
    for n in scope.get("read", ()):
        for pos in archive.paragraphs(n):
            r = archive.rows[pos]
            if r.citation:
                yield Block("委托", r.citation.quote, r.citation, scope="private")
    for r in inputs.rows:
        for q in archive.proof[r.要求号]:
            yield Block("委托" if check_round else "保留项", q.quote, q, scope="private")
    intent = [i.note.model_dump() for i in archive.plan.intent.items]
    if check_round:
        n = scope["source"]
        turn = turns[n - 1]
        projected = review_plan(inputs, turn.value)
        rows = projected.要求落实表
        yield data("委托", dict(全书落点=[x.model_dump() for x in inputs.rows]))
        yield data(
            "意图",
            dict(
                方向=p.全书方向,
                意图=intent,
                规模=guidance(archive.narrative, stage="审校", layout=upper.layout),
            ),
        )
        if inputs.slide:
            yield data(
                "前态",
                dict(
                    起点=turn.value.真实起点.model_dump(),
                    开篇档案仅作历史=facts,
                    上章实证前提=inputs.slide.settled,
                    **inputs.slide.identities(),
                    已锁章数=inputs.snapshot.last_chapter,
                ),
            )
        else:
            yield data("前态", dict(起点=opening, 状态=facts))
        yield data("候选", turn.value.model_dump(), n)
        yield data(
            "修改边界",
            dict(
                保留项=owner,
                按号核查=[x.model_dump() for x in rows],
                行动编号=f"处理范围的适用范围填第{inputs.index}卷。要求只核按号核查表，保留要求号、原句和行动落点。行动按近期各章有序行动贯穿本卷从1计，原句和计划落点取描述与简称。准备不得冒充交付。可采用时处理范围内四项列表均须为空。",
            ),
        )
        if indexed:
            yield data("修改边界", dict(全书行动原案=related))
            yield data(
                "修改边界",
                dict(
                    本卷核对清单=_directory(projected),
                    填表="每行对应一项，类别、编号、原句、计划落点逐字照录。按本轮窗口顺序核行动，"
                    "不把责任号、全书行动号或章号当行动编号。远期落点照填责任N，禁令填无。"
                    "独立核查承接的上案前提、执行者、对象、结果及保留边界，准备不能算兑现。"
                    "判定仅用成立、缺口、待查、互斥，后三者须在处理范围列明受影响编号。",
                ),
                n,
            )
        if turn.scope.get("restate"):
            prior = turn.scope["source"]
            yield data(
                "修改边界",
                dict(
                    依赖核对=local_conditions(turns[prior - 1]),
                    复核="逐条独立判断前项完成是否已经蕴含原条件。若还需另核时点、持有、身份或其他条件，"
                    "不得采用。若确实只是复述，引用仍须保留，执行时仍需实际证据。"
                    "判可采用时，把各原条件逐字列入对应后项行动编号的必要前提列表，每条独立一项，不加前缀。",
                ),
                prior,
            )
        yield data("依赖试算", turn.decision["trial"], n)
        return
    yield data(
        "全书计划",
        dict(
            方向=p.全书方向,
            意图=intent,
            起点=v.起点,
            经历=v.经历,
            预期交接=v.交接,
            相关行动=related,
            私有安排=[x.model_dump() for x in p.私有安排],
            未决项=[x.model_dump() for x in p.未决项],
        ),
    )
    yield data("开篇或交接", opening)
    yield data("关系与所知", facts)
    yield data("期限", dict(责任=owner, 原要求=[r.model_dump() for r in inputs.rows]))
    yield data(
        "篇幅",
        dict(
            本卷预估=v.篇幅,
            全书原案估计=upper.layout.target,
            展开取舍=guidance(archive.narrative, layout=upper.layout),
        ),
    )
    yield data(
        "保留项",
        dict(
            限定="每个责任号在近期承接或远期条件里恰一次。近期承接全书行动时在依据列上案:版本:行动号:结果项，逐项列出。准备只能安排前提，不得引用后卷结果作为交付。原要求保留同号依据和本人、原件等约束。"
            + INHERITANCE,
            提醒="每个近期章位至少一个行动。角色用实体号，远期只写条件。尚未发生的交接绝不可作起点。",
        ),
    )
    if indexed:
        yield data(
            "保留项",
            dict(
                承接依据目录=_basis(inputs),
                起点="逐字沿用开篇或交接的来源和收据。开篇按依据键选择记录号，每号对应一条原句。"
                "没有开篇依据时两列均空。交接照录所给章号和末段。",
                身份="已有角色、对象与受众用实体N，不用记录号或裸姓名。新对象沿用拟议类别:称呼。"
                "各方选择的主体限已有实体、本窗口行动中出现的拟议标识或待证。",
                引用="近期承接才把对应目录各项列入行动依据，逐项保留上案结果及顺序。"
                "全书自拟的承接即使没有要求号，也须引对应上案结果，不虚构要求。"
                "准备行动不引待兑现的要求或上案结果作依据。本卷可另拟行动，不占责任号，"
                "依据可填拟议或实际记录。无论承接或自拟，已核前提用记录N。"
                "本窗口行动简称全局唯一。前提引用本窗口的结果:行动简称:项号，项号从1起，"
                "不用上案编号代替本地前项。无额外条件填无。无前提填空列表。"
                "近期行动的最迟核对处用第N章或先于:本窗口行动简称，不填未定。",
            ),
        )
    for (_, hand), (task, generation, _) in zip(inputs.designs, inputs.pins, strict=True):
        yield Block(
            "保留项",
            canonical(
                dict(
                    专项决定=hand.action,
                    必要前提=hand.premises,
                    限制="在本卷选择或行动中落实，前提不作已发生事实。",
                )
            ),
            RecordRef(b, "专项结果", task, generation),
            scope="private",
        )
    if mode == "replan":
        n = scope["source"]
        yield data("保留项", turns[n - 1].value.model_dump(), n)
        if scope.get("restate"):
            yield data(
                "保留项",
                dict(
                    依赖核对=local_conditions(turns[n - 1]),
                    限定="逐条判断原条件是否仅复述所引前项的结果。仅当全部已包含时，将这些条件填无。"
                    "若存在任何独立限制或不能确认，尤其仍需在使用时确认的状态，则原样交回全案。"
                    "返回完整六栏。引用、前提组、行动、依据、起点及其他所有字段一字不改。前项仍需在正文中实现。",
                ),
                n,
            )
        else:
            yield data("保留项", turns[-1].value.处理范围.model_dump(), len(turns))


def material(candidate, inputs):
    p = candidate.proposal
    question = p.本卷问题与各方选择
    lines = [question.问题, *p.真实起点.依据原句]
    lines.extend(x.主体 + "。" + x.选择 + "。" + x.代价 for x in question.各方)
    lines.extend(render_action(a) for a in p.actions())
    lines.extend(r.准备结果 for r in p.远期条件)
    lines.extend(x.命题 + "。" + "、".join(x.允许受众) + "。" + x.解除条件 for x in p.私有披露安排)
    end = p.预期卷末
    lines.extend((*end.阶段结果, *end.未完目标, *end.后续可用条件))
    body = "\n".join(" ".join(x.splitlines()) for x in lines)
    return Material(
        inputs.snapshot.book_id,
        inputs.snapshot,
        f"第{inputs.index}卷",
        candidate.graph.version,
        candidate.digest,
        body,
        p.actions(),
        tuple(dict.fromkeys(q.quote for qs in inputs.opening.proof.values() for q in qs)),
    )


def recent(c, slide, store):
    from novel.planning.book.protocol import project

    s = slide.snapshot
    b = s.book_id
    row = c.execute(
        """SELECT start FROM chapter_impacts WHERE book_id=? AND root=?
              AND role='P03.rolling' AND version=?""",
        (b, slide.parent, slide.previous.graph.version),
    ).fetchone()
    check(row, "missing_impact")
    prior = json.loads(row[0])
    check(
        prior["origin"]["收据"] == slide.receipt
        and prior["origin"]["依据原句"] == [slide.last.quote],
        "wrong_start",
    )
    upper = slide.previous.book
    archive = opening(c, b, store)
    base = project(
        upper.proposal,
        upper.graph,
        archive.spec,
        prepare=False,
        snapshot=s,
        locked=prior["locked"],
        actual=tuple(map(tuple, prior["actual"])),
        absent=tuple(i for i in upper.graph.actions if i not in dict(prior["actual"])),
        last_receipt=slide.receipt,
    )
    check(
        base.status == "可行" and base.problem.fingerprint == prior["trial"], "stale_parent_trial"
    )
    needed = {n for d in slide.required.values() for n in d.requirements}
    rows = tuple(
        x
        for x in upper.proposal.要求落实表
        if x.要求号 in needed
        or x.行动 == "无"
        and x.止章 >= slide.window[0]
        and x.起章 <= upper.layout.ends[slide.previous.index - 1]
    )
    return Inputs(
        s,
        upper,
        archive,
        base,
        slide.previous.index,
        {},
        slide.window,
        slide.required,
        rows,
        slide.basis,
        slide,
    )
