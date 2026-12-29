"""Pick a single evidence span. W06 sees book evidence. W05 sees blinded text only."""

import re
from dataclasses import asdict, dataclass

from novel.core.material import Citation, RecordRef
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint
from novel.prompts.compile import Block
from novel.verify.revise import patch

from . import protocol as p


@dataclass(frozen=True)
class Focus:
    kind: str
    reason: str
    anchor: Citation

    @property
    def digest(self):
        return fingerprint(asdict(self))


def _line(doc, n):
    para = doc.version.paragraphs[n - 1]
    return doc.text[para.start : para.end]


# Do not suppress a character's dialogue or turn a single refrain into an error.
_PAIR = re.compile(r"(?<![^。！？])(?=([^。！？\n]+[。！？][^。！？\n]+[。！？]))")


def _duplicates(doc):
    last = set()
    for para in doc.version.paragraphs:
        n = para.number
        line = _line(doc, n)
        if not line.strip():
            continue
        pairs = set()
        if not any(ch in line for ch in '“”「」『』"'):
            for m in _PAIR.finditer(line):
                text = m[1]
                pairs.add(text)
                if text in last:
                    yield doc.version.excerpt(n, m.start(1), n, m.end(1))
        last = pairs


def _touch(a, b):
    return a.source == b.source and any(
        x.paragraph == y.paragraph and x.start < y.end and y.start < x.end
        for x in a.spans
        for y in b.spans
    )


def focus(decision, overlap):
    agg = decision.aggregate
    doc = agg.candidate
    check(
        decision.passed
        and overlap.passed
        and overlap.extract == agg.digest
        and overlap.candidate == doc,
        "unsettled_reading",
    )
    topics = []
    for d in agg.doubts:
        if len(set(d.item.可能所指)) > 1:
            topics.append(Focus("指代", d.item.所疑, d.source))
    retained = [q for i in overlap.internal if i.retained for q in i.citations]
    verdicts = dict(decision.decisions)
    for item in decision.questions:
        if verdicts.get(item.id) == "通过":
            retained.extend(item.citations)
    for d in decision.verdict.逐项裁定:
        if d.阅读疑点 == "无":
            continue
        for q in d.原句:
            if q.材料别号 == "本稿":
                anchor = doc.version.locate(q.段号, q.引句).unique()
                if d.阅读疑点 == "重复" and any(_touch(anchor, known) for known in retained):
                    continue
                topics.append(Focus(d.阅读疑点, d.理由, anchor))
    for q in _duplicates(doc):
        if not any(_touch(q, known) for known in retained):
            topics.append(Focus("重复", "相邻段落出现连续两句相同的非引语。先核是否有意复现。", q))

    def priority(d):
        x = d.anchor.spans[0]
        return d.kind != "指代", x.paragraph, x.start

    return min(topics, key=priority, default=None)


def window(agg, topic, group=None):
    doc = agg.candidate
    a, z = topic.anchor.spans[0].paragraph, topic.anchor.spans[-1].paragraph
    stop = None
    # Read one adjacent turn, following the same exchange up to its next recorded response or exit.
    for event in agg.changes:
        n = event.source.spans[0].paragraph
        if n > z and (event.item.种类 == "言语" or getattr(event.item.附项, "动作", "") == "离场"):
            stop = n if stop is None else min(stop, n)
    if stop is None:
        stop = min(len(doc.version.paragraphs), z + 1)
    if group:
        return max(group.first, a - 1), min(group.last, stop)
    return max(1, a - 1), stop


def diagnose(agg, topic, value, group=None):
    if isinstance(value, p.Keep):
        return "original"
    doc = agg.candidate
    lo, hi = window(agg, topic, group)

    def resolve(q):
        hit = doc.version.locate(q.段号, q.引句).unique()
        check(lo <= hit.spans[0].paragraph and hit.spans[-1].paragraph <= hi, "outside_reading")
        return hit

    target = resolve(value.原句)
    check(_touch(target, topic.anchor), "wrong_reading_focus")
    if isinstance(value, p.Escalate):
        return "recheck"
    for quote in value.前后依据:
        resolve(quote)
    region = resolve(value.最小范围)
    left, right = patch._offsets(doc, region)
    a, z = patch._offsets(doc, target)
    check(left <= a < z <= right and _touch(region, topic.anchor), "wrong_trial_area")
    if any(
        x.strip() in ("无", "未知", "未说明", "待证", "不确定")
        for x in (value.可能误读, value.应保留的意思和语气, value.通过条件)
    ):
        return "original"
    return "trial"


def area(decision, original, turn, topic, value, *, narrative=""):
    agg = decision.aggregate
    group = getattr(original, "group", None)
    check(diagnose(agg, topic, value, group) == "trial", "no_reading_trial")
    doc = agg.candidate
    scene = original.scene
    item = value.最小范围
    q = doc.version.locate(item.段号, item.引句).unique()
    a, b = patch._offsets(doc, q)
    left, right = patch._seams(doc, a, b, group)
    ref = RecordRef(q.source.owner_id, "试改单", decision.receipt, turn)

    def block(slot, text):
        if isinstance(text, Citation):
            return Block(slot, text.quote, text, "draft")
        return Block(slot, text, ref)

    blocks = (
        block("视角", "仅试改表达，沿用" + original.job.viewpoint + "视角。" + narrative),
        block("修改范围", patch.REPLACEMENT),
        block("问题", value.可能误读),
        block(
            "通过条件",
            value.通过条件
            + " 应保留："
            + value.应保留的意思和语气
            + "。不改事实、承诺或知情范围。",
        ),
        block("接缝", left or "章首，无左接缝。"),
        block("待换原文或原意", q),
        block("接缝", right or "章末，无右接缝。"),
    )
    basis = fingerprint([decision.digest, topic.digest, value.model_dump()])
    return patch.Patch(a, b, q, (), turn, scene, patch._parent(doc), basis, (left, right), blocks)


def inquiry(doc, agg, topic, original, view):
    lo, hi = window(agg, topic, getattr(original, "group", None))
    ref = RecordRef(doc.version.text.source.owner_id, "试读", doc.writer, doc.revision)
    out = [Block("委托", patch.narration(view) + "\n" + original.scene.required, ref)]
    for n in range(lo, hi + 1):
        text = _line(doc, n)
        if text.strip():
            q = doc.version.excerpt(n, 0, n, len(text))
            out.extend((Block("邻段", f"本稿第{n}段", ref), Block("邻段", text, q, "draft")))
    listeners = []
    for change in agg.changes:
        n = change.source.spans[0].paragraph
        if lo <= n <= hi and change.item.种类 == "言语":
            listeners.append(
                f"第{n}段{change.item.主体}对{'、'.join(change.item.附项.听者) or '未明听者'}说话。"
            )
    out.append(
        Block(
            "疑点",
            f"{topic.kind}。{topic.reason} 对准第{topic.anchor.spans[0].paragraph}段的“{topic.anchor.quote}”。"
            + "".join(listeners)
            + "原句、最小范围和前后依据均交本稿原段号与可唯一定位的连续原字。结合人物和上下文判断误读，不因篇幅偏差要求改写。",
            ref,
        )
    )
    for b in view.blocks:
        if b.slot in ("声音", "称谓"):
            out.append(Block("语气依据", b.text, b.source))
    return tuple(out)


def blind(doc, original, view, trial, area, value, pair):
    ref = RecordRef(doc.version.text.source.owner_id, "盲读", trial, 1)

    def block(slot, text):
        return Block(slot, text, ref, "anonymous")

    left, right = area._seams
    shared = (
        "上文："
        + (left.quote if left else "章首")
        + "\n下文："
        + (right.quote if right else "章末")
    )
    known = "\n".join(b.text for b in view.writer_blocks if b.slot in ("现场", "规则"))
    return (
        block("任务", patch.narration(view) + "\n" + original.scene.required),
        block("视角", original.job.viewpoint),
        block("共同上下文", shared),
        block("匿名片段", "甲\n" + pair[0]),
        block("匿名片段", "乙\n" + pair[1]),
        block("所知", known or "仅限本场已见已闻。"),
        block("悬念", value.应保留的意思和语气),
        block(
            "试改疑点",
            value.可能误读
            + " 仅按该问题比较。"
            + value.通过条件
            + " 逐字引甲乙各自片段有区别的文字。勿按片段长短或接近预估字数判优。按共同依据看是否有意义或声音损失，没有填空列表。",
        ),
    )
