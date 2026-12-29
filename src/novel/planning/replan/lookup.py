"""B03.F01 uses the same bounded book tools as V06, with no candidate or foreign source."""

from dataclasses import replace

from novel.core.material import Citation, Domain, RecordRef
from novel.core.material.model import check
from novel.memory.correction.protocol import Missing
from novel.verify.semantic import Case as Reading
from novel.verify.semantic import Concern
from novel.verify.semantic import lookup as tools

from .model import Case


def _reading(case):
    pages = (*case.initial, *case.reserve)
    check(
        case.initial
        and case.reserve
        and case.subject.strip()
        and case.question.strip()
        and all(q.source.domain == Domain.FINAL and q.spans[0].start == 0 for q in pages),
        "wrong_replan_lookup",
    )
    stop = max((q.source.local_id, q.spans[0].paragraph, q.spans[0].end) for q in pages)
    concern = Concern("局部重规划", case.question, case.subject, "行动", "补查", case.root)
    reading = Reading(
        case.snapshot,
        concern,
        case.subject,
        case.moment,
        stop,
        case.initial[0],
        case.initial,
        case.reserve,
        "待证",
    )
    return reading, Missing(判定="证据不足", 待查范围=[case.question])


def build(case: Case):
    blocks, allowed, models = tools.build(*_reading(case))
    ref = RecordRef(case.snapshot.book_id, "重规划补查", case.root, case.snapshot.memory)
    blocks = tuple(replace(b, source=ref) if isinstance(b.source, RecordRef) else b for b in blocks)
    return blocks, allowed, models


def resolve(case: Case, value) -> tuple[Citation, ...]:
    """Return only the newly selected originals. A miss leaves F01's prior evidence intact."""
    return tools.resolve(*_reading(case), value)
