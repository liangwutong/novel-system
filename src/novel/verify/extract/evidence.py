"""Resolve only supplied candidate text. Quotation coordinates do not prove event truth."""

import re
from dataclasses import asdict, dataclass, field

from novel.core.material import Citation, Domain, Span
from novel.core.material.model import check
from novel.core.rights.policy import fingerprint

from .protocol import Doubt, Event, Extract, Pending


@dataclass(frozen=True)
class Located:
    key: tuple[int, int]
    item: Event | Doubt | Pending = field(repr=False)
    citations: tuple[Citation, ...] = field(repr=False)
    requirements: tuple[Citation, ...] = field(default=(), repr=False)

    mentions: tuple[Citation, ...] = field(default=(), repr=False)

    @property
    def source(self) -> Citation:
        return self.citations[-1]


@dataclass(frozen=True)
class Batch:
    coverage: tuple[Span, ...]
    changes: tuple[Located, ...]
    doubts: tuple[Located, ...]
    unfinished: tuple[Located, ...]

    def anchors(self, version):
        def proof(q):
            return dict(
                sha=q.sha256,
                segments=[
                    (s.paragraph, s.start, s.end, version.paragraphs[s.paragraph - 1].sha256)
                    for s in q.spans
                ],
            )

        return [
            [
                dict(
                    key=r.key,
                    evidence=[proof(q) for q in r.citations],
                    requirements=[proof(q) for q in r.requirements],
                    mentions=[proof(q) for q in r.mentions],
                )
                for r in rows
            ]
            for rows in (self.changes, self.doubts, self.unfinished)
        ]


def context(candidate, owned):
    """The sole definition of what is shown. Include adjoining text, not another whole scene."""
    a, z = owned[0], owned[-1]
    ps = candidate.version.paragraphs
    before, after = [], []
    i = a.paragraph if a.start else a.paragraph - 1
    if i:
        p = ps[i - 1]
        stop = a.start or p.end - p.start
        before = [Span(i, max(0, stop - 180), stop)]
    i = (
        z.paragraph
        if z.end < ps[z.paragraph - 1].end - ps[z.paragraph - 1].start
        else z.paragraph + 1
    )
    if i <= len(ps):
        p = ps[i - 1]
        start = z.end if i == z.paragraph else 0
        after = [Span(i, start, min(p.end - p.start, start + 180))]
    return tuple(before) + owned + tuple(after)


def _matches(version, visible, evidence):
    check(evidence.材料别号 == "本稿" and evidence.引句.strip(), "wrong_candidate_quote")
    hits = version.locate(evidence.段号, evidence.引句).candidates
    options = []
    for q in hits:
        if all(
            s.paragraph in visible
            and visible[s.paragraph][0] <= s.start
            and s.end <= visible[s.paragraph][1]
            for s in q.spans
        ):
            options.append(q)
    check(options, "unseen_quote")
    return options


def _resolve(options, anchors):
    if len(options) == 1:
        return options[0]

    # A second, longer verbatim quote must identify a unique occurrence, not just a similar name.
    def contained(q, evidence):
        return all(
            any(
                a.paragraph == s.paragraph and a.start <= s.start and s.end <= a.end
                for a in evidence.spans
            )
            for s in q.spans
        )

    found = [q for q in options if any(contained(q, a) for a in anchors)]
    check(len(found) == 1, "ambiguous_quote")
    return found[0]


def _mentions(item, version, quotes):
    """A spelling is a candidate at a specific occurrence. Never merge names by text."""
    if isinstance(item, Doubt):
        return ()
    if isinstance(item, Pending):
        labels = set(item.在场者)
    else:
        labels = {item.主体, item.对象, *(v.原称 for v in item.感知者)}
        detail = item.附项
        labels.update(getattr(detail, "听者", ()))
        for field_name in (
            "地点",
            "原称",
            "新称",
            "所指",
            "交出方",
            "接收方",
            "保管处",
            "存放处",
            "能力原称",
            "器具",
            "组织",
            "授予方",
        ):
            labels.add(getattr(detail, field_name, "待证"))
    matches = {}
    for q in quotes:
        for label in labels - {"待证"}:
            if label not in q.quote:
                continue
            for span in q.spans:
                for hit in version.locate(span.paragraph, label, within=q).candidates:
                    start = hit.spans[0]
                    matches[start.paragraph, start.start, start.end] = hit
    return tuple(matches[key] for key in sorted(matches))


def _evidence(item, version, visible, owned, key):
    groups = [_matches(version, visible, q) for q in item.引句]
    anchors = [g[0] for g in groups if len(g) == 1]
    quotes = tuple(_resolve(group, anchors) for group in groups)
    point = quotes[-1].spans[-1]
    check(
        any(s.paragraph == point.paragraph and s.start < point.end <= s.end for s in owned),
        "unowned_result",
    )
    extra = getattr(getattr(item, "附项", None), "必要条件依据", ())
    return Located(
        key,
        item,
        quotes,
        tuple(_resolve(_matches(version, visible, q), anchors) for q in extra),
        _mentions(item, version, quotes),
    )


_PENDING = re.compile(
    "答应|许诺|承诺|准备|打算|约好|明日|明天|将要|拟将|尚未|还未|并未|没有|未能|没能|未曾|未交|未收|未取得|没取得|本想|拒绝|不肯|传闻|听说|据说|假如|如果"
)


_DENIAL = r"(?:[尚还仍并]?未(?:曾|能)?|没(?:有|能)?|不曾|拒绝?|不肯)"
_NO_RECEIPT = re.compile(_DENIAL + r"(?:接|收|拿到)")
_NO_DISPATCH = re.compile(_DENIAL + r"(?:交|递|给|松手)")
_RECEIPT = re.compile(r"接[过收下住稳]|收[下到]|拿到")


def _disputed_transfer(item, evidence, after):
    """Only flag contradictions. No receipt verb is required to depict an exchange."""
    dispatch = item.后态 == "已交出"
    recipient, asset = item.附项.接收方, item.对象
    denied = settled = False
    for match in re.finditer(r"[^，,；;]+", evidence + after):
        part = match.group()
        # Read through clipped negations, but never infer success from uncited text.
        cited = part[: max(0, len(evidence) - match.start())]
        if _NO_DISPATCH.search(part) or (not dispatch and _NO_RECEIPT.search(part)):
            if settled and asset not in part and recipient not in part:
                continue
            denied, settled = True, False
        elif _PENDING.search(_NO_RECEIPT.sub("", part) if dispatch else part):
            return True
        elif asset in cited and recipient in cited and _RECEIPT.search(cited):
            # A different recipient or object cannot override an earlier refusal.
            denied, settled = False, True
    return denied


def uncertainty(item, version, last, *, visible=None):
    """Check the cited sentence against its source. A suffix can contradict, never prove."""
    n = last.paragraph
    paragraph = version.paragraphs[n - 1]
    start, end = visible if visible is not None else (0, paragraph.end - paragraph.start)
    passage = version.excerpt(n, start, n, last.end).quote
    evidence = re.split("[。！？!?]", passage.rstrip("。！？!?”’"))[-1]
    after = ""
    if (
        item.种类 == "物件"
        and last.end < end
        and not passage.rstrip("”’").endswith(tuple("。！？!?"))
    ):
        suffix = version.excerpt(n, last.end, n, end).quote
        after = re.split("[。！？!?]", suffix, maxsplit=1)[0]
    if item.主体 == "待证" or item.对象 == "待证":
        return "主体或对象待辨"
    if item.种类 == "行动":
        result = item.附项.结果
        if result and evidence.count(result) == 1:
            # Look at the visible sentence even if a short quote dropped the governing marker.
            prefix = evidence.partition(result)[0].rstrip(" ：:，,“「")
            if any(m.end() == len(prefix) for m in _PENDING.finditer(prefix)):
                return "转述或意向中的结果待核"
    # This only parks a claim. Actual possession or fulfilment still needs separate evidence.
    claimed = (
        item.种类 == "物件"
        and item.附项.事项 in ("持有", "所有")
        or item.种类 == "约定"
        and item.附项.进展 in ("履行", "已履行", "部分履行", "兑现")
        or item.种类 == "行动"
        and item.附项.动作 in ("交付", "交出", "收到", "接收", "履行", "取得")
    )
    if not claimed:
        return None
    if item.种类 == "物件" and item.后态 in ("已交出", "已接收"):
        uncertain = _disputed_transfer(item, evidence, after)
    else:
        uncertain = _PENDING.search(evidence)
    if uncertain:
        return "交接或履行仍需独立结果证据"
    return None


def verify(value: Extract, candidate, batch, first, owned):
    version = candidate.version
    source = version.text.source
    check(
        source.domain is Domain.CANDIDATE
        and source.branch == candidate.branch
        and (source.local_id, source.revision) == (candidate.writer, candidate.revision),
        "wrong_branch",
    )
    check(owned and value.覆盖范围 == list(range(first, first + len(owned))), "incomplete_coverage")
    visible = {}
    for s in context(candidate, owned):
        visible[s.paragraph] = (visible.get(s.paragraph, (s.start,))[0], s.end)

    def locate(items):
        return [
            _evidence(item, version, visible, owned, (batch, k)) for k, item in enumerate(items, 1)
        ]

    doubts = locate(value.待辨)
    changes = []
    for record in locate(value.变化):
        item = record.item
        last = record.citations[-1].spans[-1]
        reason = uncertainty(item, version, last, visible=visible[last.paragraph])
        if reason:
            doubt = Doubt(所疑=reason, 可能所指=[], 引句=item.引句)
            doubts.append(
                Located((batch, len(doubts) + 1), doubt, record.citations, mentions=record.mentions)
            )
        else:
            changes.append(record)
    return Batch(owned, tuple(changes), tuple(doubts), tuple(locate(value.未完)))


def unique(rows):
    seen = set()
    for row in rows:
        identity = fingerprint(
            [row.item.model_dump(), [[asdict(s) for s in q.spans] for q in row.citations]]
        )
        if identity not in seen:
            yield row
            seen.add(identity)
