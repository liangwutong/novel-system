"""One exact candidate, the already knowable opening facts and a contiguous responsibility."""

from dataclasses import asdict, astuple
from hashlib import sha256

from novel.core.material import RecordRef, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.memory import opening
from novel.planning import chapter
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical
from novel.writing.draft.handoff import load

from .evidence import context
from .protocol import guide


def _pin(citation):
    ref = asdict(citation)
    del ref["quote"]
    return canonical(ref)


def seam(c, store, snapshot, plan, draft):
    """Recover the signed first W04 seam, keeping its Z1 task anchor distinct."""
    from novel.memory import continuity
    from novel.planning.chapter.continuation import read
    from novel.writing.release.seam import excerpt

    chain = continuity.read(c, store, snapshot, receipt=plan.start_receipt)
    cue = read(c, store, snapshot, plan.start_receipt, chain=chain)
    call = draft.manifest["calls"][0]
    pins = [(ref, h) for slot, ref, h in call["origins"]["blocks"] if slot == "接缝"]
    check(plan.start == (cue.pin.quote,) and len(pins) == 1, "wrong_chapter_seam")
    ref, h = pins[0]
    moment = call["moment"]
    first = plan.proposal.场次与候选材料编号[0]
    if not cue.direct or first.time_cut or first.视角 != cue.viewpoint:
        from novel.writing.release.seam import transition

        source = RecordRef(snapshot.book_id, "章计划", plan.chapter, plan.version)
        start = transition(call["viewpoint"])
        check(
            canonical(ref) == canonical(asdict(source)) and h == sha256(start.encode()).hexdigest(),
            "wrong_chapter_seam",
        )
        return None
    q = excerpt(chain, cue, snapshot, plan.task, moment)
    if canonical(ref) != _pin(q):
        # An explicit H01 view may extend through the end of the locked scene.
        # Reopen exactly the signed coordinates. E08 rechecks the live view before lock.
        anchor = cue.pin.spans[0]
        spans = ref.get("spans")
        check(moment > 0 and spans and spans[0]["start"] <= anchor.start, "wrong_chapter_seam")
        end = chain.tail[-1].spans[-1]
        q = chain.last.version.excerpt(anchor.paragraph, spans[0]["start"], end.paragraph, end.end)
    check(canonical(ref) == _pin(q) and h == q.sha256, "wrong_chapter_seam")
    return q


def load_candidate(c, store, snapshot, parent, segment):
    if not segment:
        return load(c, store, snapshot, parent)
    from novel.writing.scenes import ledger

    ledger.current(c, snapshot, segment, store=store)
    return ledger.load(c, store, snapshot, parent)


def _carried(c, snapshot, plan, segment, call):
    """Only project the same visible state that was actually released to this W04."""
    from novel.writing.scenes.visible import carry

    moment = call["moment"]
    state = carry(c, snapshot, plan, segment, call["viewpoint"], moment)
    ref = RecordRef(snapshot.book_id, "场接续", segment.parent, segment.epoch)
    actual = [(slot, h) for slot, r, h in call["origins"]["blocks"] if r == asdict(ref)]
    sent = [("本书原段", line) for line in state.lines] + [("接缝", state.start)]
    check(
        actual == [(slot, sha256(text.encode()).hexdigest()) for slot, text in sent],
        "wrong_scene_seam",
    )
    return [
        (
            "前场实发接缝" if slot == "接缝" else "前场可见状态",
            Block(
                "前态", text, ref, moment=moment, cutoff=snapshot.last_chapter, reason=segment.chain
            ),
        )
        for slot, text in sent
    ]


def inputs(c, store, snapshot, candidate, *, segment=None):
    check(candidate.chapter == snapshot.last_chapter + 1, "wrong_chapter")
    plan = chapter.results(c, snapshot)
    check(
        plan.task == (segment.root if segment else candidate.parent)
        and plan.receipt == candidate.manifest["plan"]
        and plan.branch == candidate.branch,
        "wrong_chapter",
    )
    # Intersect currently effective facts with citations actually sent to this writer.
    call = candidate.manifest["calls"][0]
    check(call.get("viewpoint") and type(call.get("moment")) is int, "missing_scene_scope")
    moment = call["moment"]
    pins = {
        (canonical(ref), h)
        for slot, ref, h in call["origins"]["blocks"]
        if slot in ("本书原段", "接缝")
    }
    from novel.planning.chapter.entrance import approved_records

    scoped = approved_records(
        plan,
        segment.first if segment else 1,
        segment.last if segment else len(plan.proposal.场次与候选材料编号),
    )
    effective = {r.id for r in opening.happened(c, snapshot, day=moment or None)} | scoped
    visible = []
    versions = {}
    disclosed = {r.id: r for r in opening.disclosable(c, snapshot)}
    if scoped:
        disclosed.update({r.id: r for r in opening.planning(c, snapshot).records if r.id in scoped})
    for r in disclosed.values():
        if r.id not in plan.records.values() or r.kind not in (
            "事件",
            "事实",
            "行使",
            "关系",
            "言语",
            "说法",
        ):
            continue
        for q in opening.evidence(c, store, snapshot, r.id, versions=versions):
            if (_pin(q), q.sha256) in pins:
                label = (
                    "说法"
                    if r.kind in ("言语", "说法")
                    else "已核"
                    if r.id in effective
                    else "待证"
                )
                if not scoped or (label, q) not in visible:
                    visible.append((label, q))
    if segment and segment.prior:
        visible.extend(_carried(c, snapshot, plan, segment, call))
    elif snapshot.last_chapter:
        if sent := seam(c, store, snapshot, plan, candidate):
            visible.append(("上章实发接缝", sent))
    return candidate, call["viewpoint"], moment, visible


def remaining(obj, prior, *, selected=None):
    """Even zero-length paragraphs need coverage. Supplemental runs own a fixed ordered subset."""
    ps = obj.version.paragraphs
    if selected is not None:
        check(
            all(type(i) is int and 1 <= i <= len(ps) for i in selected)
            and tuple(sorted(set(selected))) == selected,
            "invalid_recheck",
        )
        ps = tuple(ps[n - 1] for n in selected)
    index = offset = 0
    for span in prior:
        check(
            index < len(ps) and span.paragraph == ps[index].number and span.start == offset,
            "coverage_gap",
        )
        end = ps[index].end - ps[index].start
        check(span.end <= end and (span.end > offset or not end), "coverage_gap")
        if span.end == end:
            index += 1
            offset = 0
        else:
            offset = span.end
    return tuple(
        Span(p.number, offset if i == 0 else 0, p.end - p.start) for i, p in enumerate(ps[index:])
    )


def shorten(candidate, spans):
    if len(spans) > 1:
        return spans[: len(spans) // 2]
    s = spans[0]
    check(s.end - s.start > 1, "extract_budget")
    p = candidate.version.paragraphs[s.paragraph - 1]
    text = candidate.text[p.start + s.start : p.start + s.end]
    mid = len(text) // 2
    end = max(text.rfind(ch, 0, mid) for ch in "。！？!?") + 1
    return (Span(s.paragraph, s.start, s.start + (end or mid)),)


def assemble(inputs, previous, batch, first, owned, *, segment=None, merge=None):
    obj, viewpoint, moment, facts = inputs
    ref = RecordRef(
        obj.version.text.source.owner_id, "场稿" if segment else "候选", obj.writer, obj.revision
    )
    blocks = []

    def add(slot, text):
        blocks.append(Block(slot, text, ref, moment=moment))

    phase = "合章核对"
    scene = "1"
    if segment or merge:
        phase = "逐场暂记" if segment else "合章复提（邻段仅辨义，不据邻场推定知情）"
        segment = segment or merge
        scene = (
            str(segment.first)
            if segment.first == segment.last
            else f"{segment.first}至{segment.last}"
        )
    add(
        "任务",
        f"{phase}。材料别号本稿，第{obj.chapter}章第{scene}场，视角{viewpoint}，故事时点{moment or '未明'}，第{batch}批。仅登记结果落在责任区间的变化，邻文只辨义。"
        "首次实际制成或拾得无主的单件重要物品并由本人持有，行动填取得，前态填新制或无主，后态填已持有。"
        "原句要能辨认取得者、物件和取得经过。交接另按物件登记，不能用单纯出现、查验、愿望、转述或所有权推定首次持有。"
        "现场见证或公开发生的行动，用同项引句覆盖行为和能证实现场感知的原句。感知者按原称登记，群体可用原文中的群称。所见所闻逐字截取含原称与反应的可定位短句，分别核清亲见、听到和事后转述。没有实据不补写。",
    )
    prior = []
    if previous:
        prior = [dict(临时键=r.key, 变化=r.item.model_dump()) for r in previous.changes]
    labels = [label for label, _ in facts]
    prior_info = dict(上批待核变化=prior, 开篇依据=labels)
    if obj.chapter > 1:
        prior_info = dict(
            上批待核变化=prior,
            依据=labels,
            说明="开篇事实仅为当时状态，按上章接缝衔接。本稿无据处不补设。",
        )
    if merge:
        prior_info = dict(
            上批待核变化=prior,
            依据=labels,
            说明="按实发前态核对，前批在场者与听闻只属相应时地，不向后场移植。跨段结果归实际完成处，尚未完成的动作续交。",
        )
    elif segment and segment.prior:
        prior_info = dict(
            上批待核变化=prior,
            依据=labels,
            说明="前场仅按本次可见状态和实发接缝承接。未完动作未证结果，不登记为完成。",
        )
    add("前态", canonical(prior_info))
    for _, q in facts:
        blocks.append(q if isinstance(q, Block) else Block("前态", q.quote, q, moment=moment))
    add(
        "未完",
        canonical(
            dict(
                待辨=[r.item.model_dump() for r in previous.doubts] if previous else [],
                未完=[r.item.model_dump() for r in previous.unfinished] if previous else [],
            )
        ),
    )
    for s in context(obj, owned):
        tag = "负责" if s in owned else "邻文"
        add("候选原段", f"本稿第{s.paragraph}段 {tag} [{s.start},{s.end})")
        if s.start != s.end:
            q = obj.version.excerpt(s.paragraph, s.start, s.paragraph, s.end)
            if q.quote.strip():
                blocks.append(Block("候选原段", q.quote, q, scope="draft", moment=moment))
    add(
        "责任区间",
        canonical(
            [dict(号=i, 段=s.paragraph, 起=s.start, 止=s.end) for i, s in enumerate(owned, first)]
        ),
    )
    add("字段表", guide())
    manifest = dict(
        alias="本稿",
        candidate=fingerprint(obj.manifest),
        branch=obj.branch,
        writer=obj.writer,
        revision=obj.revision,
        text=obj.version.text.sha256,
        viewpoint=viewpoint,
        moment=moment,
        owned=[list(astuple(s)) for s in owned],
        sources=[[b.slot, fingerprint(b.text)] for b in blocks],
    )
    return tuple(blocks), manifest
