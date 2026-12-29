"""Intersect the role's visible scope before ordering any candidate materials."""

from novel.core.material import Citation, Domain, MaterialError, RecordRef
from novel.core.rights import Action, Reader, Use
from novel.prompts import RoundKey

from .model import Block, CompileError, External, require

# Receiver policy. B03 runs under its host's rights, never broader ones.
_ANONYMOUS = {"L01", "L02", "L03", "L05", "L06"}
_PRIVATE = set(
    "L04 L07 P01 P02 P03 P04 P05 P06 P07 P09 W01 V02 V03 V06 F01 F02 F03 F04 F05".split()
)
_DRAFT = set("L07 W01 W06 V01 V02 V04 V06 F04".split())
_EXTERNAL_SLOT = {
    "L01": "责任原文",
    "L02": "原段与事件",
    "L03": "原文",
    "L05": "候选与目录",
    "L06": "原文",
    "L07": "双方材料",
}
_READ_ONLY = {"L01", "L03", "L06"}


def present(value):
    return type(value) is str and bool(value.strip())


def position(value):
    return type(value) is int and 0 <= value < 2**63


def visible(request, key, blocks, purpose, cutoff, moment):
    host = key.mode.split(".")[0] if key.card == "B03" else key.card
    result = []
    for b in blocks:
        require(type(b) is Block and present(b.slot), "invalid_block")
        require(b.scope in ("visible", "private", "draft", "anonymous", "proposal"), "scope")
        require(
            position(b.cutoff)
            and position(b.moment)
            and (b.audience is None or type(b.audience) is tuple and all(map(present, b.audience)))
            and (b.purpose is None or present(b.purpose))
            and type(b.subjects) is tuple
            and all(map(present, b.subjects))
            and (b.reason is None or present(b.reason)),
            "metadata",
        )
        if (
            b.cutoff > cutoff
            or b.moment > moment
            or (b.audience is not None and host not in b.audience)
            or (b.purpose is not None and b.purpose != purpose)
            or (b.scope in ("private", "proposal") and host not in _PRIVATE)
            or (b.scope == "proposal" and key.mode.endswith("alternate"))
        ):
            continue
        if host in _ANONYMOUS:
            require(b.scope == "anonymous" and type(b.source) is RecordRef, "anonymize_first")
        require(present(b.text), "empty_block")
        src = b.source
        if type(src) is Citation:
            origin = src.source
            require(src.quote == b.text, "wrong_quote")
            try:
                origin.check_scope(request.book_id, branch=request.branch)
            except MaterialError:
                raise CompileError("wrong_source") from None
            require((origin.domain is Domain.CANDIDATE) == (b.scope == "draft"), "source_scope")
            if origin.domain is Domain.CANDIDATE:
                continued = host == "W04" and key.mode == "continue" and b.slot == "接缝"
                require(host in _DRAFT or continued, "branch")
            if origin.domain is Domain.COMMISSION:
                require(origin.revision == request.expected.commission, "commission_revision")
        else:
            require(
                type(src) is RecordRef and src.book_id == request.book_id and b.scope != "draft",
                "wrong_source",
            )
        require(b.trim in ("keep", "summary", "old"), "trim")
        result.append(b)
    return tuple(dict.fromkeys(result))


def prepare_reading(request, key, receiver, purpose, external):
    if external is None:
        require(key.card not in _EXTERNAL_SLOT or key.card == "L05", "missing_original")
        return None
    require(type(external) is External and type(external.reader) is Reader, "reader")
    use = external.use
    require(
        type(use) is Use
        and use.receiver == receiver
        and use.purpose == purpose
        and use.project == request.book_id,
        "wrong_use",
    )
    if use.mode is Action.EXAMPLE:
        require(
            external.question is None
            or (present(external.question) and len(external.question.splitlines()) == 1),
            "reading_question",
        )
        if key.card == "W04":
            require(
                type(external.selections) is tuple and len(external.selections) == 1, "one_example"
            )
    else:
        # U12 Use enforces the legal annotation, selection and comparison roles.
        require(key.card in _EXTERNAL_SLOT and external.question is None, "wrong_reading")
    reading = external.reader.prepare(use, external.selections)
    require(all(c.source.domain is Domain.EXTERNAL for c in reading.citations), "wrong_domain")
    if use.mode is Action.EXAMPLE:
        require(len({c.source.owner_id for c in reading.citations}) <= 2, "too_many_examples")
    return reading


def reading_blocks(key, reading, external):
    if not reading:
        return ()
    result = []
    if external.question:
        result.append(Block("阅读问题", external.question, key, "question"))
    slot = _EXTERNAL_SLOT.get(key.card, "外部范例")
    for citation in reading.citations:
        result.append(Block(slot, citation.quote, citation, "external"))
    return tuple(result)


def arrange(registry, template, local, reading, external, tools):
    key = template.key
    spec = registry.rounds[key]
    required = spec.required
    for code in template.parts:
        if code.startswith("S"):
            required += registry.rounds[RoundKey(code)].required
    allowed = required + spec.optional
    generated = []
    if tools or key.card == "B03":
        descriptions = "\n".join(f"{t}　{registry.tools[t]}" for t in tools)
        generated.append(Block("操作", descriptions or "无可用操作", key, "tools"))
    if template.task_question:
        name = {"stop": "停读问句", "contrast": "对照问句"}.get(key.mode, "点读问题")
        generated.append(Block(name, template.task_question, key, "question"))
    reserved = {b.slot for b in generated}
    if key.card in _READ_ONLY:
        reserved.add(_EXTERNAL_SLOT[key.card])
    for b in local:
        require(b.slot in allowed and b.slot not in reserved, "unexpected_slot")
        require(
            b.trim == "keep"
            or (b.slot in spec.optional and b.slot in {"本书原段", "示例", "语气依据", "可比经历"}),
            "protected_slot",
        )

    items = (*local, *generated, *reading_blocks(key, reading, external))
    present_slots = {b.slot for b in items}
    if reading and key.card == "P07":
        present_slots.add("获准变化或阅读材料")
    require(set(required) <= present_slots, "missing_required")
    if key.card == "W04":
        seams = {b.source for b in items if b.slot == "接缝"}
        items = tuple(
            b
            for b in items
            if not (b.slot == "本书原段" and type(b.source) is Citation and b.source in seams)
        )
    if key.card == "V04":
        # Left and right seam share one slot. Sorting by slot would put them on the same side.
        return items
    # Preserve upstream narrative order within a slot. The end always returns to
    # the current task, editorial question or the literal unfinished exchange.
    start, end = _BOUNDARIES.get(key.card, ((), ()))
    middle = tuple(s for s in allowed if s not in start and s not in end)
    order = (*start, *middle, "阅读问题", "外部范例", *end)
    ranks = {s: i for i, s in enumerate(order)}

    def rank(block):
        # A trial can restate the current task after its unmodified prose. This is
        # an ordinary visible instruction, never a citation or another seam.
        if (
            key.card == "W04"
            and key.mode == "trial"
            and block.slot == "现场"
            and type(block.source) is RecordRef
            and block.source.category == "章位提醒"
        ):
            return len(order) + 1
        return ranks.get(block.slot, len(order))

    return tuple(sorted(items, key=rank))


_BOUNDARIES = {
    "A02": (("许可范围", "硬条件"), ("匿名两案", "可比经历")),
    "W01": (("接收端", "用途"), ("既发材料",)),
    "W04": (("任务", "叙述", "现场", "规则"), ("本书原段", "接缝")),
    "P01": (("问题",), ("开场", "条件", "责任清单")),
    "P03": (("问题", "全书计划"), ("开篇或交接", "关系与所知", "期限", "篇幅", "保留项", "范围")),
    "P05": (("父问题", "修改范围", "本案"), ("本书依据", "交付要求")),
    "P07": (("章位", "起点", "委托", "本案"), ("前情", "称谓与所知", "期限", "修改范围")),
    "V01": (("任务", "前态", "未完"), ("责任区间",)),
    "I01": (("委托版", "表头", "责任段"), ("邻段",)),
    "I03": (("表头", "委托原段"), ("范围",)),
    "L05": (("匿名问题",), ("余量",)),
    "L06": (("问题", "目录", "已读范围"), ("未解处", "点读问题", "停读问句", "对照问句")),
    "V02": (("模式", "原文"), ("责任目录",)),
}
