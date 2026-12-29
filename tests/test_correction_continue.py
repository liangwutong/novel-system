"""N07. Even a completed ordinary impact must not authorize a changed premise."""

import pytest

from novel.memory.correction import Doubt, prepare
from novel.memory.replay import Replay
from novel.workflow import graph
from novel.workflow.continue_book import advance
from tests.continuation_fixtures import line
from tests.test_continue_chain import approved as approved
from tests.test_continue_chain import assigned as assigned
from tests.test_continue_chain import base as base
from tests.test_continue_chain import comparison_for as comparison_for
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import fixture as fixture
from tests.test_continue_chain import library as library
from tests.test_continue_chain import opened as opened
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import planned as planned
from tests.test_continue_chain import ready as ready
from tests.test_continue_chain import released as released
from tests.test_continue_chain import source as source
from tests.test_correction_flow import send

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


def test_case_N07_previous_dispatch_cannot_outlive_its_correction(
    first_lock, ordinary_first, approved
):
    gate, _ = ordinary_first
    db, storage, gw = gate.db, gate.store, gate.release.gateway
    state = Replay(gate.service, storage)
    issued = advance(gw, storage, first_lock.receipt_id)
    assert issued.successors
    prior = first_lock.actual
    e = state.project(prior).events[0]
    case = db.read(
        lambda c: prepare(
            c,
            storage,
            prior,
            Doubt("误认", "沈禾查账时，原句能证明知悉的范围吗？", (e.event,), ((1, 1, 1),)),
        )
    )
    q = dict(材料别号="M1", 段号=1, 引句=line(1))
    reply = dict(
        旧判断="单独登记沈禾感知“查清1号船”",
        当时依据=[q],
        新依据=[q],
        已查范围=["M1"],
        受影响项=[],
        解释="原句当面查验不能证明旁人也看见了船号。",
        结论=dict(
            判定="需要更正",
            替代解释="保留查清动作，撤去另行推断的见证。",
            适用时段="本场当时",
            可见者=[],
            修订=dict(
                操作="重提",
                处置=dict(类型="更正"),
                发生日=0,
                变化=e.row.item.model_dump() | dict(感知者=[], 引句=[q]),
            ),
        ),
    )
    from novel.memory.correction import protocol

    protocol.validate(case, protocol.Answer.model_validate(reply))
    updated = send(approved, gate, case, reply)
    checkpoint = state.resume()
    assert checkpoint.receipt == first_lock and checkpoint.stage == "impact"
    assert checkpoint.task != first_lock.successors[0] and checkpoint.snapshot == updated.actual
    assert not db.read(lambda c: graph.valid(c, graph.current(c, gate.book, issued.successors[0])))
    result = advance(gw, storage, first_lock.receipt_id)
    assert result.receipt_id != issued.receipt_id and result.actual == updated.actual
    assert not result.successors
    assert state.resume().frames == checkpoint.frames
