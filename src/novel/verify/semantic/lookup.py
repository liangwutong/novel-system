"""B03.V06 can select but never enlarge the evidence window pinned for this case."""

from dataclasses import replace

from novel.core.material import Citation, RecordRef
from novel.core.material.model import check
from novel.gateway.tools.protocol import Proceed, Read, Return
from novel.planning.split.protocol import LOOK, READ, Look, options
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from . import protocol
from .model import Case


def _window(case):
    pages = {}
    copies = {}
    materials = protocol._materials(case, case.reserve)
    for q in materials.values():
        chapter = protocol._chapter(case, q)
        edition = q.source, q.text_sha256, q.original_sha256
        p = q.spans[0].paragraph
        check(
            copies.setdefault(chapter, edition) == edition and (chapter, p) not in pages,
            "mixed_semantic_material",
        )
        pages[chapter, p] = q
    initial = {f"M{n}": q for n, q in enumerate(case.initial, 1)}
    windows = {}
    read = False
    for alias, q in initial.items():
        ch, p = protocol._chapter(case, q), q.spans[0].paragraph
        offsets = {0: q}
        for step in (-1, 1):
            for d in (step, step * 2):
                if (ch, p + d) not in pages:
                    break
                other = pages[ch, p + d]
                offsets[d] = other
                read = read or other in case.reserve
        windows[alias] = offsets
    tools = (LOOK, READ) if read else (LOOK,) if case.reserve else ()
    return initial, windows, tools


def build(case: Case, first: protocol.Answer):
    initial, windows, tools = _window(case)
    ref = RecordRef(case.snapshot.book_id, "语义复核", case.concern.index, case.snapshot.memory)
    task = dict(
        问题=case.concern.question,
        类型=case.concern.kind,
        对象=case.concern.person,
        视角=case.viewpoint,
        时点=case.moment,
        待查=first.仍未定,
        取证="查本书只查本次对象。具体问题照录问题或一个待查项。已有线索可空，或用已读编号或原文短句。回读按材料编号及段号偏移，含两端，连同锚段最多三段。退回须逐项引用已见原句。",
    )
    limits = dict(
        剩余补查=int(bool(tools)),
        已读=list(initial),
        允许偏移={k: sorted(v) for k, v in windows.items()} if READ in tools else {},
    )
    blocks = [Block("任务", canonical(task), ref, "private")]
    blocks.extend(
        replace(b, slot="可见依据") for b in protocol.blocks(case) if b.slot == "相关原段"
    )
    blocks.append(Block("回执和余额", canonical(limits), ref, "private"))
    return tuple(blocks), tools, options(tools)


def resolve(case: Case, first: protocol.Answer, value) -> tuple[Citation, ...]:
    initial, windows, tools = _window(case)
    if isinstance(value, Proceed):
        return ()
    if isinstance(value, Return):
        for q in value.依据:
            protocol._locate(initial, q)
        return ()
    if isinstance(value, Look):
        clue = value.已有线索.strip()
        check(
            LOOK in tools
            and value.对象 == case.concern.person
            and value.具体问题 in (case.concern.question, *first.仍未定)
            and (not clue or clue in initial or any(clue in q.quote for q in case.initial)),
            "outside_semantic_lookup",
        )
        # Sparse passages can be found by the visible name or a verbatim clue, never by coordinates.
        return tuple(
            q
            for q in case.reserve
            if value.对象 in q.quote or (clue and clue not in initial and clue in q.quote)
        )[:3]
    check(isinstance(value, Read) and READ in tools, "disabled_semantic_tool")
    selected = set()
    for item in value.条目:
        window = windows.get(item.材料编号)
        a, b = item.起段偏移, item.止段偏移
        check(
            window and a <= b and a in window and b in window and b - a < 3, "outside_semantic_read"
        )
        selected.update(window[n] for n in range(a, b + 1))
    return tuple(q for q in case.reserve if q in selected)
