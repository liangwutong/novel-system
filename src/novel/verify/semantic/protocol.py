"""V06. One scoped question. Recover exact substrings from the evidence actually sent."""

from dataclasses import replace
from hashlib import sha256
from typing import Literal

from pydantic import Field

from novel.core.material import Citation, Domain, RecordRef, Span
from novel.core.material.model import check
from novel.gateway.schema import StrictModel
from novel.gateway.tools.protocol import Evidence, Text
from novel.prompts.compile import Block
from novel.prompts.compile.model import canonical

from .model import Case


class Answer(StrictModel):
    问题: Text
    所查范围: list[Text] = Field(min_length=1)
    前引: list[Evidence] = Field(min_length=1)
    后引: list[Evidence]
    可证结论: Text
    仍未定: list[Text]
    建议: Literal["沿用", "补记", "纠正", "待查"]
    适用的人: Text
    时点: int = Field(ge=0)
    层次: Text


def _chapter(case, q):
    if q.source.domain == Domain.CANDIDATE:
        return case.snapshot.last_chapter + 1
    return q.source.local_id


def _touches(anchor, q):
    s = q.spans[0]
    return (
        q.source == anchor.source
        and q.text_sha256 == anchor.text_sha256
        and q.original_sha256 == anchor.original_sha256
        and any(
            t.paragraph == s.paragraph and t.start < s.end and s.start < t.end for t in anchor.spans
        )
    )


def _materials(case, extra):
    items = (*case.initial, *extra)
    check(
        case.initial
        and len(set(items)) == len(items)
        and all(q in case.reserve for q in extra)
        and any(_touches(case.anchor, q) for q in case.initial),
        "wrong_semantic_range",
    )
    for q in items:
        src = q.source
        src.check_scope(case.snapshot.book_id, branch=case.branch)
        s = q.spans[0]
        check(
            len(q.spans) == 1
            and len(q.quote) == s.end - s.start
            and q.quote.strip()
            and (_chapter(case, q), s.paragraph, s.end) <= case.cutoff
            and (
                src.domain == Domain.FINAL
                and src.local_id <= case.snapshot.last_chapter
                or src.domain == Domain.CANDIDATE
                and src.local_id == case.writer
                and src == case.anchor.source
                and q.text_sha256 == case.anchor.text_sha256
            ),
            "outside_semantic_scope",
        )
    return {f"M{i}": q for i, q in enumerate(items, 1)}


def blocks(case: Case, *, first=None, extra=()) -> tuple[Block, ...]:
    check(bool(extra) == (first is not None), "missing_semantic_readback")
    if first is not None:
        validate(case, first)
    materials = _materials(case, extra)
    item = case.concern
    ref = RecordRef(case.snapshot.book_id, "语义复核", item.index, case.snapshot.memory)

    def private(slot, text):
        return Block(slot, text, ref, scope="private")

    out = [private("问题", item.question), private("类型", item.kind)]
    anchors = []
    for label, q in materials.items():
        s = q.spans[0]
        if _touches(case.anchor, q):
            t = next(span for span in case.anchor.spans if span.paragraph == s.paragraph)
            anchors.append(
                dict(
                    材料编号=label,
                    段号=s.paragraph,
                    起字=max(s.start, t.start) + 1,
                    止字=min(s.end, t.end),
                )
            )
        out.append(
            private(
                "相关原段",
                f"{label} 第{_chapter(case, q)}章第{s.paragraph}段，第{s.start + 1}至{s.end}字。",
            )
        )
        out.append(
            Block(
                "相关原段",
                q.quote,
                q,
                scope="draft" if q.source.domain == Domain.CANDIDATE else "private",
                cutoff=min(_chapter(case, q), case.snapshot.last_chapter),
            )
        )
    out.extend(
        (
            private(
                "边界",
                canonical(
                    dict(
                        截止章段末码点=case.cutoff,
                        适用的人=item.person,
                        触发位置=anchors,
                        所查范围=list(materials),
                        引用要求="原样交回问题、适用的人、时点和所查范围。前后引按原文先后，逐条列材料编号、原段号、唯一引句。"
                        "至少一处引句覆盖触发位置的相关原字。同段可分引两处。仍未定逐项写明缺口，无缺口交空数组。无后引时可证结论填待证，建议待查，列明缺口，不推断拒绝。",
                    )
                ),
            ),
            private("视角", case.viewpoint),
            private("时点", str(case.moment)),
            private("前态", case.previous),
        )
    )
    if first is not None:
        out.append(private("首轮记录", canonical(first.model_dump())))
    return tuple(out)


def _locate(materials, e):
    q = materials.get(e.材料编号)
    check(q and q.spans[0].paragraph == e.段号, "wrong_semantic_origin")
    text = e.引句
    offset = q.quote.find(text)
    check(offset >= 0 and offset == q.quote.rfind(text), "unresolved_semantic_quote")
    start = q.spans[0].start + offset
    return replace(
        q,
        spans=(Span(e.段号, start, start + len(text)),),
        quote=text,
        sha256=sha256(text.encode()).hexdigest(),
    )


def validate(case: Case, answer: Answer, *, extra=()) -> tuple[Citation, ...]:
    materials = _materials(case, extra)
    check(
        answer.问题 == case.concern.question
        and answer.适用的人 == case.concern.person
        and answer.时点 == case.moment
        and answer.所查范围 == list(materials)
        and answer.前引,
        "wrong_semantic_question",
    )
    if not answer.后引:
        check(answer.建议 == "待查" and answer.可证结论 == "待证", "missing_semantic_response")
    if answer.建议 == "待查":
        check(
            any(s.strip() not in ("", "无", "待证", "未说明") for s in answer.仍未定),
            "missing_semantic_gap",
        )
    quotes = tuple(_locate(materials, e) for e in (*answer.前引, *answer.后引))
    check(any(_touches(case.anchor, q) for q in quotes), "missing_semantic_anchor")
    previous = (0, 0, 0)
    for q in quotes:
        s = q.spans[0]
        ch = _chapter(case, q)
        check(previous <= (ch, s.paragraph, s.start), "wrong_semantic_order")
        previous = ch, s.paragraph, s.end
    return quotes
