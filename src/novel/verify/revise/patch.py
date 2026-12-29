"""E05. Project one confirmed correction into a fresh V04 request and splice it locally."""

from dataclasses import asdict, dataclass

from novel.core.material import Citation, Domain, RecordRef
from novel.core.material.model import check, number
from novel.core.rights.policy import fingerprint
from novel.library.ingest import comparison_char
from novel.prompts.compile import Block
from novel.verify.extract import Aggregate
from novel.writing import receive


@dataclass(frozen=True, slots=True, repr=False)
class TerminalRepair:
    """Only the factual coverage and the separately attested closing disposition."""

    aggregate: Aggregate
    receipt: int
    digest: str
    responsibilities: tuple[int, ...]
    hard_targets: tuple[str, ...]
    status = "revision"


@dataclass(frozen=True, slots=True, repr=False)
class Patch:
    start: int
    end: int
    original: Citation
    hard_targets: tuple[str, ...]
    turn: int
    _scene: receive.Scene
    _parent: str
    _basis: str
    _seams: tuple[Citation | None, Citation | None]
    _blocks: tuple[Block, ...]

    @property
    def digest(self):
        return fingerprint(asdict(self))

    def blocks(self):
        return self._blocks


def _parent(doc):
    src = doc.version.text.source
    doc.version.text.verify(doc.text.encode())
    check(
        src.domain is Domain.CANDIDATE
        and src.local_id == doc.writer
        and src.branch == doc.branch
        and src.revision == doc.revision
        and doc.version.text.sha256 == doc.manifest["text_sha256"],
        "wrong_parent",
    )
    return fingerprint([asdict(src), doc.parent, doc.chapter, doc.manifest])


def _offsets(doc, q):
    first, last = q.spans[0], q.spans[-1]
    ps = doc.version.paragraphs
    return ps[first.paragraph - 1].start + first.start, ps[last.paragraph - 1].start + last.end


def _windows(doc, spans):
    """Join adjacent responsibility fragments only. Keep line endings from the parent."""
    groups = []
    stop = -1
    ps = doc.version.paragraphs
    for s in sorted(spans, key=lambda x: (x.paragraph, x.start)):
        check(s.paragraph <= len(ps), "wrong_range")
        p = ps[s.paragraph - 1]
        a, b = p.start + s.start, p.start + s.end
        check(b <= p.end, "wrong_range")
        if a == b:
            continue
        if not groups or doc.text[stop:a].strip("\r\n"):
            groups.append((s, s))
        elif b > stop:
            groups[-1] = groups[-1][0], s
        stop = max(stop, b)
    check(groups, "empty_repair")
    return tuple(doc.version.excerpt(x.paragraph, x.start, y.paragraph, y.end) for x, y in groups)


def _responsibility(agg, ids):
    check(
        ids
        and all(type(n) is int for n in ids)
        and 1 <= ids[0] <= ids[-1] <= len(agg.coverage)
        and tuple(ids) == tuple(range(ids[0], ids[-1] + 1)),
        "wrong_range",
    )
    window = _windows(agg.candidate, agg.coverage[ids[0] - 1 : ids[-1]])
    check(len(window) == 1, "wrong_range")
    return window[0]


def _targets(report, overlap):
    agg = report.aggregate
    doc = agg.candidate
    check(
        report.receipt
        and report.status in ("revision", "passed")
        and overlap.candidate == doc
        and overlap.extract == agg.digest
        and overlap.status in ("passed", "verify", "rewrite"),
        "unsettled_review",
    )
    if isinstance(report, TerminalRepair):
        check(overlap.passed, "terminal_needs_pass")
        return _responsibility(agg, report.responsibilities), report.hard_targets, (), ()
    if overlap.status == "verify":
        decisions = dict(report.decisions)
        check(
            overlap.questions
            and all(decisions.get(q.id) in ("通过", "返修正文") for q in overlap.questions),
            "unchecked_repetition",
        )
    hard = dict(report.hard_targets)
    targets = []
    for item in report.repairs:
        targets.append((_responsibility(agg, item.最小范围), hard.get(item.项号)))
    check(bool(targets) == (report.status == "revision"), "unsettled_review")
    risks = []
    for a in overlap.actions:
        check(a.status == "rewrite" and a.public, "unsettled_overlap")
        risks.extend((w, a.public) for w in _windows(doc, a.local))
    check(bool(risks) == (overlap.status == "rewrite") and (targets or risks), "no_repair")
    # Prioritize a hard requirement. Other regions must be reassessed against the new text.
    chosen = next((w for w, k in targets if k), (targets or risks)[0][0])
    keys = tuple(dict.fromkeys(k for w, k in targets if w == chosen and k))
    return chosen, keys, tuple(w for w, _ in targets if w != chosen), risks


def _seams(doc, start, end, group=None):
    """The nearest nonempty fragment on either side, each bounded as in V01."""
    ps = doc.version.paragraphs

    def find(left):
        for p in reversed(ps) if left else ps:
            if group and not group.first <= p.number <= group.last:
                continue
            a, b = (p.start, min(start, p.end)) if left else (max(end, p.start), p.end)
            if a >= b:
                continue
            if left:
                a = max(a, b - 180)
            else:
                b = min(b, a + 180)
            if doc.text[a:b].strip():
                return doc.version.excerpt(p.number, a - p.start, p.number, b - p.start)
        return None

    return find(True), find(False)


def _fold(text):
    return "".join(map(comparison_char, text))


def narration(view):
    """Reuse only the approved narration, including the book's scale, in the new review."""
    return next(b.text for b in view.writer_blocks if b.slot == "叙述" and b.scope == "visible")


REPLACEMENT = (
    "仅交替换文字，不含两侧接缝。按本处动作与语气自然收住，不凑字，不为缩短篇幅省去必要细节。"
)


def prepare(report, overlap, scene, *, turn, narrative="", group=None):
    """Project a verified decision using the approved public W04 assignment."""
    number(turn, 1)
    doc = report.aggregate.candidate
    parent = _parent(doc)
    check(
        turn <= 2
        and not scene.trial
        and doc.chapter == scene.chapter
        and (group.unit.first if group else doc.manifest["scene"]) == scene.number,
        "wrong_repair",
    )
    original, hard, other, risks = _targets(report, overlap)
    start, end = _offsets(doc, original)
    seams = _seams(doc, start, end, group)
    flagged = [(*_offsets(doc, q), text) for q, text in risks]
    hidden = tuple(filter(None, (_fold(doc.text[a:b]) for a, b, _ in flagged)))
    affected = [text for a, b, text in flagged if a < end and start < b]
    excluded = [_offsets(doc, q) for q in other] + [(a, b) for a, b, _ in flagged]
    call = (group.part.candidate if group else doc).manifest["calls"][0]
    ref = RecordRef(original.source.owner_id, "修订单", report.receipt, turn)

    def block(slot, text):
        if isinstance(text, Citation):
            return Block(slot, text.quote, text, scope="draft", moment=call["moment"])
        return Block(slot, text, ref, moment=call["moment"])

    def seam(q, left):
        if not q:
            return block("接缝", "章首，无左接缝。" if left else "章末，无右接缝。")
        x, y = _offsets(doc, q)
        if any(a < y and x < b for a, b in excluded) or any(s in _fold(q.quote) for s in hidden):
            return block("接缝", "左接缝已隐去。" if left else "右接缝已隐去。")
        return block("接缝", q)

    first, last = original.spans[0], original.spans[-1]
    location = (
        f"第{scene.chapter}章第{scene.number}场，第{first.paragraph}段第{first.start + 1}字至"
        f"第{last.paragraph}段第{last.end}字。{REPLACEMENT}"
    )
    problem = "".join(dict.fromkeys(affected))
    if isinstance(report, TerminalRepair):
        problem = "仅依本场已给条件补足实际结果，写清由谁完成、对谁生效。保留已成立的事实。"
    elif report.repairs:
        problem += (
            "本处未满足已核定的要求。须当场完成的结果不能用意向或承诺代替。"
            if hard
            else "只纠正此处与本场委托不符的叙写，保留已经成立的事实。"
        )
    blocks = (
        block("视角", f"定点返修。沿用{call['viewpoint']}视角。{narrative}"),
        block("修改范围", location),
        block("问题", problem),
        block("通过条件", "符合本场原意，另写本处表达并衔接两侧。" if affected else scene.required),
        seam(seams[0], True),
        block("待换原文或原意", scene.required if affected else original),
        seam(seams[1], False),
    )
    if hidden:
        public = _fold("".join(b.text for b in blocks))
        check(not any(s in public for s in hidden), "unsafe_repair")
    basis = fingerprint([report.receipt, report.digest, report.aggregate.digest, overlap.digest])
    return Patch(start, end, original, hard, turn, scene, parent, basis, seams, blocks)


def _echo(q, text, left):
    if not q:
        return False
    edge = _fold(q.quote)
    new = _fold(text)
    if len(edge) < 4:
        return bool(edge) and (text.startswith(q.quote) if left else text.endswith(q.quote))
    if edge in new:
        return True
    a, b = (edge, new) if left else (new, edge)
    return any(a[-n:] == b[:n] for n in range(4, min(len(a), len(b)) + 1))


def splice(patch, current_candidate, replacement):
    doc = current_candidate
    check(
        _parent(doc) == patch._parent and _offsets(doc, patch.original) == (patch.start, patch.end),
        "changed_parent",
    )
    old = doc.version.verify(patch.original)
    check(type(replacement) is str and replacement, "invalid_replacement")
    check(replacement.strip() != old.strip(), "unchanged")
    check(
        not replacement.strip(" \t").startswith(("\n", "\r"))
        and not replacement.strip(" \t").endswith(("\n", "\r"))
        and not any(
            line.strip().startswith(("修改说明", "修订说明", "返修说明"))
            for line in replacement.splitlines()
        )
        and receive.accepts(replacement, patch._scene),
        "invalid_replacement",
    )
    left, right = patch._seams
    check(
        not _echo(left, replacement, True) and not _echo(right, replacement, False), "repeated_seam"
    )
    text = doc.text[: patch.start] + replacement + doc.text[patch.end :]
    check(receive.accepts(text, patch._scene), "chapter_scope")
    return text
