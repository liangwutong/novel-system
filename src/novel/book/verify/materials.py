"""Only the independent mode can run before seeing the candidate interpretation."""

import re
from collections import Counter
from dataclasses import asdict, replace

from novel.book.extract import materials as first
from novel.book.resolve import materials as second
from novel.core.material import RecordRef
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.prompts.routes import archived

from . import repair
from .protocol import HARD, ambiguous, conflicting, misplaced

_START = re.compile(
    r"(?:开篇|开场|开头|故事开始|第一章|第1章)(?![之以]?[前后])|从[^。！？\n]{1,80}(?:写起|开始|起笔)"
)


def opening(rows):
    """Look only at original outline paragraphs, never at I01's proposed interpretation."""
    return [
        n
        for n, row in rows.items()
        if row.file == 1 and row.citation and _START.search(row.citation.quote)
    ]


def select(state, inputs):
    rows = inputs.rows
    if state.follow:
        scope = dict(state.follow)
    else:
        unused = sorted(rows.keys() - state.done)
        if not unused:
            if not archived():
                return next(iter(state.deferred.values()), None)
            return None
        group = unused[:32]
        if not archived():
            # Budget by verdicts, not just paragraphs. Expand linked clauses below.
            count = Counter(p.段号 for v in state.candidates.values() for p in v.item.段号与原句)
            size = 0
            for index, n in enumerate(group):
                size += max(1, count[n])
                if size > 16 and index:
                    group = group[:index]
                    break
        scope = dict(mode="compare", paragraphs=group, retry=False)
    if scope["mode"] != "compare":
        return scope
    paragraphs = set(scope["paragraphs"])
    ids = {
        i
        for i, v in state.candidates.items()
        if any(p.段号 in paragraphs for p in v.item.段号与原句)
    }
    # Never separate the two clauses of a requirement, or the sides of an alleged conflict.
    active = {n: v.item for n, v in state.candidates.items() if v.item.类别 in HARD}
    superseded = {g.新旧编号[1] for g in state.groups if g.决定 == "明确修订"}
    opposites = [
        (n, j)
        for n, a in active.items()
        if n not in superseded and a.类别 == "禁令"
        for j, b in active.items()
        if j not in superseded and conflicting(a, b)
    ]
    while True:
        before = len(ids)
        for rule in state.conditions:
            group = {rule.lhs, rule.rhs, rule.owner} - {None}
            if group & ids:
                ids.update(group)
        for n, j in opposites:
            if n in ids or j in ids:
                ids.update((n, j))
        paragraphs.update(p.段号 for i in ids for p in state.candidates[i].item.段号与原句)
        ids.update(
            i
            for i, v in state.candidates.items()
            if any(p.段号 in paragraphs for p in v.item.段号与原句)
        )
        if before == len(ids):
            break
    opposed = [(n, j) for n, j in opposites if n in ids]
    scope.update(ids=sorted(ids), paragraphs=sorted(paragraphs), opposed=opposed)
    risk = {p for p in paragraphs if ambiguous(rows[p])}
    risk.update(q.段号 for q in inputs.questions if q.段号 in paragraphs)
    risk.update(p.段号 for pair in opposed for i in pair for p in active[i].段号与原句)
    starts = set(opening(rows)) if not archived() else set()
    for i in ids:
        v = state.candidates[i]
        if v.item.类别 == "禁令" or i in state.uncertain:
            risk.update(p.段号 for p in v.item.段号与原句)
        if not archived():
            for p in v.item.段号与原句:
                if misplaced(v.item, p.原句) or (
                    v.item.类别 in ("前史", "开场") and starts - {p.段号}
                ):
                    risk.add(p.段号)
    for rule in state.conditions:
        linked = {rule.lhs, rule.rhs, rule.owner} - {None}
        positions = {p.段号 for i in linked for p in state.candidates[i].item.段号与原句}
        if linked & ids and (rule.pending or len({rows[p].file for p in positions}) > 1):
            risk.update(positions)
    if risk - state.readings.keys():
        return dict(
            mode="independent",
            paragraphs=sorted(risk),
            review=scope["paragraphs"],
            retry=scope["retry"],
            context=scope.get("context", []),
            **({"late": scope["late"]} if "late" in scope else {}),
        )
    return scope


_WHOLE = (
    "先按段号连读材料1的完整大纲，再回到本轮责任段。背景仅供辨义，不借其原句作证，不为背景段交结果。"
    "沿故事时间辨认每次经历，先定开篇前已成立的前史、当时状态及此后才发生的动作。"
    "分清说者、听者和被谈论的人。后文揭示真相能纠正对前文的理解，不能使人物提前知情，"
    "也不能抹去此前确实有过的误解。分别核对否定指向动作还是消息内容。"
)
_FIELDS = (
    "把类别、时间、原称、动作、内容和条件连读成完整事件。原称按该动作的主体登记，"
    "别把受事或在场者并入主体。转述时分别核对谁在说、消息中谁在做和谁当时相信。"
    "单个字段都能在原文找到，也要核实拼在一起是否颠倒主客体、错接动作或改变原意。"
)


def blocks(book, scope, state, inputs):
    mode = scope["mode"]
    paragraphs = scope["paragraphs"]
    ids = scope.get("ids", [])
    anchor = RecordRef(book, "委托", 1, 1)
    # Do not inherit a neighbour's headers or unrelated linked attachments from I01.
    keep = set(paragraphs)
    queue = list(keep)
    while queue:
        more = set(inputs.rows[queue.pop()].context) - keep
        keep.update(more)
        queue.extend(more)
    rows = {n: replace(inputs.rows[n], links=()) for n in keep}
    scale = (
        "正文篇幅只作偏好，逐项核对原话、范围和规模，不补数值。即使语气严格也不建硬界，"
        "误列要求、禁令或数字关系判解释过强。人物写字等故事内条件另核。"
        if any(row.citation and first.scale_hint(row.citation.quote) for row in rows.values())
        else ""
    )
    context = []
    timing = ""
    if "opening" in scope:
        timing = (
            "按原委托辨认从何处起笔。开篇相关段号"
            + canonical(scope["opening"])
            + "仅供对照，不为责任范围外的段落交结果。按事件分别说明开篇前已成立、开场状态、"
            "开篇后待发生或时序未明。大纲已写出后果不代表开场已发生。"
            "区分故事时间、叙述章位、知情者和读者公开时点；材料段号只定位出处，不能据此授权披露。"
            "辨清姓名与动作的边界，逐字核对原句。"
        )
    if scope.get("explicit_only"):
        timing += (
            "先按同段主语、动作衔接、说话人与前文所指辨义，再看已提供的同一材料相邻原段。"
            "已有清楚指向就按原称理解，仍有多个具体所指才待辨，不凭距离猜人。"
            "保留大纲写定的事件及限制，即使没有命令措辞。区分事件本身和未规定的实现细节。"
            "地点是否相同、消息由谁接收、采取什么办法等均按原话核实，未指定时留给创作，"
            "不补成硬要求、禁令或已发生事实。只有明确交由创作决定的事项才列明确留白。"
        )
        if mode == "compare":
            timing += (
                "仅在原句明示的独立事项确实未登记时另列漏项，理由指出漏掉的含义。"
                "候选忠实保留原句的未说明可判原文支持；擅自填实或加强约束判解释过强。"
                "原文未规定不等于漏提、指代未定或材料不足。确实缺上下文才列待补原句。"
            )
        elif mode == "I01":
            timing += "如实保留有据的行动和条件，未指定字段填未说明，不照搬旧判断的猜测。"
    if "late" in scope:
        timing += (
            "回到原句独立复核未绑定的先后和未经证实的补充。按开篇锚点核对动作发生时间，"
            "开篇前的承诺不说明承诺已履行，开篇后待发生的事不得列为前史。"
            "条件、目的或叙述次序本身不能证明两事有先后。仅在原话写定事件次序时保留先于，"
            "条件仍随动作保留，不编造关系端点、受事、时点或结果。"
        )
    if scope.get("carry") and mode == "I01":
        timing += "同句中不同动作分别保留自己的对象。未写明对象的动作不借用另一动作的对象。"
    if scope.get("expand_context"):
        timing += (
            "对照同一材料的上下文，逐句分清动作发出者、受事和时间修饰对象。"
            "可保留原文未指明的归属，切勿把含混的时间或称呼强行补成确定身份。"
            "事实中保留原称、原话和目的，不等于把两个称谓合并为同一实体。"
            "归并只判断候选间有无必要关联。单项能独立保留且无须合并时可保持不同。"
            "若仍有影响行动、身份或披露的实质歧义，继续待辨。邻段不新增候选。"
        )
    background = dict.fromkeys((*scope.get("context", []), *scope.get("opening", [])))
    if scope.get("whole"):
        timing += _WHOLE
        if mode != "independent":
            timing += _FIELDS
        if mode == "compare":
            timing += (
                "字段连读与原意相悖判解释过强，理由指出具体错处。仅表述不同、含义一致仍可支持。"
            )
        # Context never enters the evidence index, candidate list or correction scope.
        background = sorted(
            set(background) | {n for n, row in inputs.rows.items() if row.file == 1}
        )
    for n in background:
        cite = inputs.rows[n].citation
        if cite and n not in keep:
            slot = {"I01": "邻段", "I02": "重叠提及"}.get(mode, "表头")
            label = f"关联原话段号{n}"
            if scope.get("explicit_only"):
                row = inputs.rows[n]
                label += f" 材料{row.file} 第{row.unit.number}段"
            if scope.get("whole") and inputs.rows[n].file == 1:
                label += " 大纲背景，仅供辨义"
            context.extend((Block(slot, label, anchor), Block(slot, cite.quote, cite)))
    if mode == "I02":
        # Unversioned pending turns must reproduce the original packet byte for byte.
        # Re-extracted claims have new IDs, so a new turn needs its own source lookup.
        mentions = (
            second.locate(rows, {i: state.candidates[i] for i in ids})
            if "revision" in scope
            else tuple(m for m in inputs.mentions if m.candidate in ids)
        )
        current = replace(
            inputs,
            rows=rows,
            candidates=state.candidates,
            mentions=mentions,
        )
        history = repair.comparison(state, scope)
        audit = [v.model_dump() for v in history.逐项核对 if v.来源段号 in paragraphs]
        if "later" in scope:
            # Pre-correction IDs are no longer valid in this resolution task.
            refs = {(p.段号, p.原句) for n in ids for p in state.candidates[n].item.段号与原句}
            audit = [
                dict(段号=v.来源段号, 原句=v.原句, 疑点=v.理由)
                for v in history.逐项核对
                if (v.来源段号, v.原句) in refs and v.判定 != "原文支持"
            ]
        issue = Block(
            "修订证据",
            "按原句重新独立辨认，勿继承上轮判断。"
            + (timing if "late" in scope else "")
            + "核查范围："
            + canonical(audit),
            anchor,
        )
        material = second.pack(
            book,
            current,
            ids,
            revision=scope.get("revision", 1),
            event_labels=scope.get("event_labels", False),
        )
        return (*material, issue, *context)
    _, material = first.pack(rows, paragraphs, book)
    if mode == "I01":
        targets = [state.candidates[i].item.原称与内容.model_dump() for i in scope["replace"]]
        if timing:
            targets = [
                dict(候选号=i, 条目=state.candidates[i].item.model_dump()) for i in scope["replace"]
            ]
        issues = (
            repair.issues(state, scope)
            if "gaps" in scope
            else [v.model_dump() for v in state.checks[-1].逐项核对 if v.来源段号 in paragraphs]
        )
        limits = Block(
            "委托版",
            "只重提本轮漏项或解释不符的要求，不重列已核实的其他条目。"
            "依原句核清数字、上下界、例外、否定、强度，明确无界填无界。"
            + scale
            + timing
            + (
                "只重提指定候选与漏项。旧判即使支持也须独立重核。未明的公开时点填未说明。"
                "后续情节按原文强度区分必写与可选，不自行加码。姓名尾字不得借作动作首字。"
                if timing
                else ""
            )
            + (repair.reminder(state, scope) if "gaps" in scope else "")
            + "跨原责任段用原称指向。需复核的解释和本轮问题："
            + canonical([targets, issues]),
            anchor,
        )
        return (
            limits,
            *(b for b in material if b.slot in ("委托版", "责任段", "表头")),
            *(context or [Block("邻段", "无。", anchor)]),
        )
    result = [
        replace(b, slot="委托原段" if b.slot == "责任段" else "表头")
        for b in material
        if b.slot in ("责任段", "表头")
    ]
    result.extend(context)
    bounds = canonical(paragraphs)
    if mode == "independent":
        result.append(
            Block(
                "范围",
                scale + timing + "独读。只按原段号逐段提交必要含义与其他可能读法。段号" + bounds,
                anchor,
            )
        )
        return tuple(result)
    related = state.linked(ids)
    group = [g.model_dump() for g in state.groups if set(g.候选号).intersection(ids)]
    proposal = dict(
        候选=[dict(候选号=n, 条目=state.candidates[n].item.model_dump()) for n in sorted(related)],
        关联=group,
        条件=[asdict(r) for r in state.conditions if r.owner in related],
        未决编号=sorted(state.uncertain & related),
    )
    readings = [v.model_dump() for p, v in state.readings.items() if p in paragraphs]
    questions = [q.model_dump() for q in inputs.questions if q.段号 in paragraphs]
    checklist = dict(候选号=ids, 疑点=questions)
    if scope.get("recheck"):
        checklist["局部重提复核"] = state.corrections
        if scope.get("explicit_only") and any(c.get("未明示待核") for c in state.corrections):
            timing += (
                "每条未明示待核都须在逐证目录之外另交一行，段号与完整原句照录。即使同句已有候选号也要另交。"
                "若确属未作规定，候选号或漏项和判定均填无须登记；若原文已有明确事项仍未登记，"
                "分别填漏项、漏提。理由据原文独立说明。不得省略、合并或沿用前一轮猜测。"
            )
        timing += (
            "按原文核清各批新号是否纠正旧项、补齐漏项，仍缺的列漏项，重复或过强的判解释过强。"
            "同句不同事实逐项保留。旧号与旧判只供核查，不为退出的旧号交结果。"
        )
    result.extend(
        (
            Block("候选与归并", canonical(proposal), anchor),
            Block("独读记录", canonical(readings), anchor),
            Block("待核项", canonical(checklist), anchor),
            Block(
                "范围",
                scale
                + timing
                + (
                    "对照独读和原文。误把后续情节写成既成事实、擅自提前公开或姓名粘入动作，"
                    "均判解释过强，理由点明字段和原文依据。仅标出处而无公开依据时按未说明处理。"
                    if timing
                    else ""
                )
                + "对照。逐项逐原句核对，候选号填十进制字符串。无候选填漏项或无须登记，"
                "空段原句填（空段）。待补原句列需回查的本轮段号，冲突双方互列被影响事项中的候选号。"
                "范围只列责任段号" + bounds,
                anchor,
            ),
        )
    )
    return tuple(result)
