"""F05 quotes the exact book, including its earliest visible headings."""

from typing import Literal

from novel.book.extract.protocol import Number, Text
from novel.core.material.model import check
from novel.gateway.schema import StrictModel


class Evidence(StrictModel):
    章号: Number
    位置: Literal["正文", "卷名", "章名"]
    段号: Number
    引句: Text


class Finding(StrictModel):
    要求编号: Number
    原话: list[Text]
    核对范围: list[Number]
    判定: Literal["已满足", "待核实", "已确认违反"]
    章段和引句: list[Evidence]
    理由: Text
    待补动作: list[Text]
    核验号: list[Text]


class Report(StrictModel):
    逐项: list[Finding]
    已核编号: list[Number]
    冲突证据: list[Evidence]
    复核范围: list[Number]


def _position(doc, display, q):
    check(q.章号 <= len(doc.frames), "outside_book")
    page = doc.frames[q.章号 - 1]
    if q.位置 == "正文":
        text = doc.pages.get((q.章号, q.段号))
    else:
        check(
            display["chapter_titles" if q.位置 == "章名" else "volume_titles"],
            "hidden_heading",
        )
        check(q.段号 == 1, "wrong_title_position")
        text = page.title if q.位置 == "章名" else page.volume_title
        if q.位置 == "卷名":
            check(q.章号 == 1 or doc.frames[q.章号 - 2].volume != page.volume, "wrong_volume_start")
    check(text and text.count(q.引句) == 1, "ungrounded_final_quote")
    return q.章号, q.段号


def assess(doc, report):
    display = doc.presentation
    ids = [r.number for r in doc.requirements]
    scope = [f.chapter for f in doc.frames]
    checks = [f.receipt for f in doc.frames]
    check([x.要求编号 for x in report.逐项] == report.已核编号 == ids, "incomplete_findings")
    check(report.复核范围 == scope, "incomplete_book")
    for q in report.冲突证据:
        _position(doc, display, q)
    status = "evidence" if report.冲突证据 else "satisfied"
    for r, f in zip(doc.requirements, report.逐项, strict=True):
        check(f.原话 == list(r.quotes), "wrong_commission")
        pending = f.判定 == "待核实"
        check(bool(f.待补动作) == pending, "wrong_supplement")
        check(f.核对范围 == scope and f.核验号 == checks, "missing_coverage")
        body = []
        for q in f.章段和引句:
            chapter, p = _position(doc, display, q)
            if q.位置 == "正文":
                body.append((chapter, p, q.引句))
        if f.判定 == "已确认违反":
            status = "breach"
        elif pending:
            if status != "breach":
                status = "evidence"
        elif r.kind != "禁令":
            target = [(n, p, t) for n, p, t in body if r.start <= n <= r.stop]
            check(
                target and set(r.preparation) <= {n for n, _, _ in body}, "missing_result_or_setup"
            )
            if r.evidence:
                check(
                    any(
                        ch == n and pos == p and (t in quote or quote in t)
                        for n, p, t in target
                        for ch, _, pos, quote in r.evidence
                    ),
                    "wrong_fulfillment",
                )
    return status
