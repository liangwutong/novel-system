"""I04 reads original order. The independent I03 turn cannot see a proposed interpretation."""

import re
from dataclasses import dataclass

from novel.book import extract, verify
from novel.core.material import RecordRef
from novel.core.material.model import check
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .ledger import dependencies
from .protocol import digest, indexed_quotes, permissions


@dataclass(frozen=True)
class Inputs:
    rows: dict
    active: dict
    unresolved: dict
    ranges: tuple
    permitted: dict
    basis: str


def read(c, book, store, allow, *, through_step=None):
    checked = verify.results(c, book, through_step=through_step)
    check(checked.publishable, "verification_paused")
    rows = extract.read(c, book, store)
    active = {i: v.item for i, v in checked.approved.items() if i not in checked.superseded}
    ranges = tuple(
        tuple(range(a, b + 1))
        for a, b in c.execute(
            "SELECT first_no,last_no FROM extract_batches WHERE book_id=? ORDER BY batch", (book,)
        )
    )
    return Inputs(
        rows,
        active,
        checked.unresolved,
        ranges,
        permissions(book, checked, allow),
        digest(checked.receipts),
    )


def changed_paragraphs(previous, current):
    """Dependency check, never a transfer of rights between books or commission revisions."""

    def stamp(row):
        return (
            row.file,
            row.unit.number,
            row.unit.kind,
            row.unit.item,
            row.context,
            row.links,
            row.version.paragraphs[row.unit.number - 1].sha256,
        )

    changed = {n for n, v in previous.items() if n not in current or stamp(v) != stamp(current[n])}
    for n, v in previous.items():
        if changed.intersection(v.context):
            changed.add(n)
    return tuple(sorted(changed))


def groups(turns):
    return [t for t in turns if t.decision["action"] == "batch"]


def next_scope(inputs, turns):
    if not turns:
        return dict(mode="main", paragraphs=list(inputs.rows))
    last = turns[-1]
    data = last.decision
    action = data["action"]
    if action == "final":
        return None
    if action == "independent":
        return dict(
            mode=action, source=data["source"], review=data["review"], paragraphs=data["paragraphs"]
        )
    if action == "compare":
        scope = dict(last.scope, mode=action)
        if len(scope["review"]) > 1:
            scope["indexed"] = True
        return scope
    if action == "batch":
        batches = groups(turns)
        if len(batches) < len(inputs.ranges):
            return dict(mode="batch", paragraphs=list(inputs.ranges[len(batches)]))
        key = set()
        for part in batches:
            paragraphs = part.scope["paragraphs"]
            key.update((paragraphs[0], paragraphs[-1]))
            for n in paragraphs:
                r = inputs.rows[n]
                if r.citation and re.search(
                    "转折|然而|但是|却|原来|转而|直到|语气|文风|语感|视角|叙述|呼应",
                    r.citation.quote,
                ):
                    key.add(n)
                if r.links:
                    key.add(n)
                    key.update(r.links)
            for _, note in part.value.entries():
                key.update(dependencies(note))
        return dict(mode="merge", paragraphs=sorted(key))
    flags = {"read": "reread", "rewrite": "rewrite", "reopen": "reopened"}
    scope = dict(last.scope, **{flags[action]: True})
    if scope.get("compact"):
        for field in ("compact", "review_parent", "prior_packet", "prior_scope"):
            scope.pop(field)
    return scope


def _originals(book, inputs, scope, slot, examples):
    selected = set(scope["paragraphs"])
    order = set(selected)
    for n in selected:
        order.update(inputs.rows[n].context)
    for n in sorted(order):
        row = inputs.rows[n]
        label = slot if n in selected else ("表头" if slot == "委托原段" else slot)
        desc = f"段号{n} 材料{row.file} 第{row.unit.number}段"
        if n in examples:
            desc += " 用户自选示例，只作样文"
        if n not in selected:
            desc += " 上下文"
        if not row.citation:
            desc += " （空段）"
        yield Block(label, desc, RecordRef(book, "段标", n, 1))
        if row.citation and row.citation.quote.strip():
            yield Block(label, row.citation.quote, row.citation)


def blocks(book, scope, inputs, turns, examples):
    mode = scope["mode"]
    paragraphs = set(scope["paragraphs"])
    anchor = RecordRef(book, "委托", 1, 1)
    if mode in ("independent", "compare"):
        yield from _originals(book, inputs, scope, "委托原段", examples)
        if mode == "independent":
            yield Block(
                "范围",
                "独读，逐段说明原文能确定的含义。段号" + canonical(sorted(paragraphs)),
                anchor,
            )
            return
        original = turns[scope["source"] - 1].value
        notes = [n.model_dump() for _, n in original.entries() if n.编号 in scope["review"]]
        yield Block("候选与归并", canonical(notes), anchor)
        yield Block("独读记录", canonical(turns[-1].value.model_dump()), anchor)
        yield Block(
            "待核项",
            "核合理推断能否作为参考，不可提升为要求。" + canonical(scope["review"]),
            anchor,
        )
        if scope.get("indexed"):
            refs = indexed_quotes(original, scope)
            pairs = [[n, p, key, text] for (n, p, key), text in refs.items()]
            yield Block(
                "范围",
                f"只审合理推断，不重做委托提取。以下{len(pairs)}行均须独立判断，给出判定和理由。"
                "每行为[候选号或漏项,来源段号,原句代号,已核引句]。逐项核对前两字段照表填写，原句填该行原句代号。"
                "同句对应多个推断仍逐条核。被影响事项只填其他受影响的解释编号，无则空列表。"
                "支持不足撤下相应推断，全支持才可发布。待补原句留空。范围填"
                + canonical(sorted(paragraphs))
                + "。"
                + canonical(pairs),
                anchor,
            )
            return
        yield Block(
            "范围",
            "按本轮解释编号的十进制字符串填候选号，逐编号及原句审查。"
            "证据不足时撤下相应推断。段号" + canonical(sorted(paragraphs)),
            anchor,
        )
        return
    title = {
        "main": "整读模式",
        "batch": "分批模式，保留本组开头、转折、声音、呼应与收尾的原文依据。短版留空",
        "merge": "合读模式，依分批记录与回取的关键原段核对全书",
    }[mode]
    if scope.get("compact"):
        title += (
            "。按复核后的委托重新整读。只提炼牵动全篇的意图、声音和创作余地，通常共三至六项即可。"
            "事实、事件、禁令和硬要求全表另行交给规划器，不逐项抄录或重做核验。"
            "每项须有具体失效条件。明确项对应候选只填一个核准号，按该号的段号与原句选择依据。"
            "为节约输出，明确项的引句和解释可同填该句代号，段号和强度仍照录，程序将两处还原为逐字原句。"
            "合理推断仍须逐字引用委托原句，简述理由和另一种读法。未明列查过段号和缺项，可创作列依据或查过段号。"
            "可见短版只选公开清单内完整原句，条目编号用本次明确项编号，空清单交空数组"
        )
    elif scope.get("brief") and not scope.get("rewrite"):
        title += (
            "。提炼影响故事走向和写法的关键意图，保留重要限定和分歧。核准事实另行入库，不逐条转抄。"
            "每项都要写具体失效条件，说明哪项依据变化后应撤回，不得填未说明。"
            "明确项的对应候选只填一个核准编号，依据的段号和引句照录该候选的段号与原句，解释取其中一句。"
            "合理推断写明原文依据、理由和另一种读法，不升格为要求。未明须列查过段号和缺项，可创作须有依据或查过段号"
        )
        if mode != "batch":
            title += (
                "。可见短版仅选公开清单内的明确项，条目编号填本轮意图编号，候选号填其对应核准编号"
            )
    yield Block(
        "委托",
        title + "。段号按委托原序。明确项只引已核原句，解释逐字写该句，强度沿用条目类别。"
        "合理推断、可创作、未明依次填参考、可选、未明。每项编号唯一。"
        "只记本项实际依赖的段号。标明影响开场、身份、结局或硬要求的推断。"
        "不适用的文字填未说明，列表留空。需回读段号只列仍需授权回读上下文的原段。",
        anchor,
    )
    yield from _originals(book, inputs, scope, "关键原段" if mode == "merge" else "委托", examples)
    if examples.intersection(paragraphs):
        yield Block(
            "示例", "仅按样文处理的段号：" + canonical(sorted(examples & paragraphs)), anchor
        )
    if mode == "merge":
        for n, part in enumerate(groups(turns), 1):
            yield Block(
                "分批记录", canonical(part.value.model_dump()), RecordRef(book, "意图分批", n, 1)
            )

    def related(item):
        return mode != "batch" or any(r.段号 in paragraphs for r in item.段号与原句)

    active = {str(n): v.model_dump() for n, v in inputs.active.items() if related(v)}
    unsettled = {
        str(n): v.item.model_dump() for n, v in inputs.unresolved.items() if related(v.item)
    }
    if scope.get("compact"):
        for n, item in active.items():
            for i, proof in enumerate(item["段号与原句"], 1):
                proof["代号"] = f"引{n}-{i}"
    yield Block("核准条目", canonical(active), anchor)
    yield Block("未定项", canonical(unsettled), anchor)
    allowed = list(inputs.permitted) if mode != "batch" else []
    yield Block(
        "公开范围",
        "按清单原序选用完整获准句，不拼接或改写。各列为候选号、段号、短句、强度。"
        "空表不外露。" + canonical(allowed),
        anchor,
    )
    if scope.get("rewrite"):
        prior = turns[-1].value.model_dump(exclude={"可见短版"})
        yield Block(
            "公开范围",
            (
                "仅重拟可见短版。整书意图、叙述与阅读感受、可变处和待辨处三个私有列表均交空数组，程序沿用原件。"
                "条目编号填下列明确项编号，候选号和逐字依据须与该项及公开清单同时一致。有疑问交空列。"
                if scope.get("brief")
                else "仅重拟可见短版，其他字段原样保留。有疑问交空列。"
            )
            + canonical(prior),
            anchor,
        )
    if scope.get("reopened"):
        yield Block("核准条目", "已更新证据。未获得核准的解释不能列为明确。", anchor)
    if scope.get("reread"):
        yield Block("委托", "已回取获准上下文。仍无法确认的列未明。", anchor)
