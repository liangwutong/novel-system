"""A real locked handover triggers only a provisional change of method."""

from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.workflow import graph
from tests.test_commission_verify import transport
from tests.test_impact_loss import approved as approved
from tests.test_impact_loss import assigned as assigned
from tests.test_impact_loss import base as base
from tests.test_impact_loss import comparison_for as comparison_for
from tests.test_impact_loss import first_lock as first_lock
from tests.test_impact_loss import fixture as fixture
from tests.test_impact_loss import library as library
from tests.test_impact_loss import loss as loss
from tests.test_impact_loss import opened as opened
from tests.test_impact_loss import ordinary_first as ordinary_first
from tests.test_impact_loss import planned as planned
from tests.test_impact_loss import ready as ready
from tests.test_impact_loss import released as released
from tests.test_impact_loss import source as source
from tests.test_impact_loss import window_plan as window_plan

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def worker(gate, case, client=None):
    from novel.planning.replan import Replan

    return Replan(
        client or gate.release.gateway,
        gate.store,
        Receiver("F01", "deepseek", "cn", 0, False, False),
        case,
    )


def propose(case):
    from tests.test_replan_protocol import answer

    (line,) = [x for x in case.lines if x.editable]
    new = line.action.model_dump()
    new["行动"]["描述"] = "许川摊开原账册，沈禾在许川手中核对第二行，查清2号船。"
    new["前提"] = []
    return answer(case, {line.key: new})


def dispatch(gate, case, source, value):
    job = worker(gate, case).job()
    packet = gate.release.gateway.prepare(job)
    assert "原账册" in packet.compiled.user and not job.stream and job.external is None
    if job.schema.key.card == "B03":
        assert "叙事规模" not in packet.compiled.user and "待展开" not in packet.compiled.user
    else:
        assert job.schema.key.card == "F01"
        assert "叙事规模" in packet.compiled.user and "待展开" in packet.compiled.user
    tape, client = transport(source, job.step, packet.frozen, value)
    answer = worker(gate, case, client).execute()
    tape.finish()
    return answer


@pytest.fixture
def replan_case(first_lock, ordinary_first):
    from novel.planning.replan import prepare

    gate, _ = ordinary_first
    case = gate.db.read(lambda c: prepare(c, gate.store, first_lock.actual, first_lock.receipt_id))
    assert case and case.lines[0].editable
    return gate, case


@pytest.fixture
def provisional(replan_case, approved):
    gate, case = replan_case
    w = worker(gate, case)
    if case.reserve:
        assert w.schedule() == "B03"
        assert dispatch(gate, case, approved[1], dict(决定="继续")) is None
    assert w.schedule() == w.schedule() == "F01"
    job = w.job()
    assert not job.tools and job.schema.key.card == "F01"
    draft = dispatch(gate, case, approved[1], propose(case))
    return gate, case, draft


def test_case_N10_replay_cannot_publish_or_double_send(provisional):
    gate, case, draft = provisional
    w = worker(gate, case)
    assert draft == w.result() == w.execute()
    assert w.schedule() == "done"
    assert set(draft.changes) == {case.lines[0].key} and draft.quotes
    assert not draft.changes[case.lines[0].key].前提
    assert draft.changes[case.lines[0].key].执行者 == case.lines[0].action.执行者
    assert not draft.ready

    def verify(c):
        assert graph.head(c, gate.book) == case.snapshot
        assert c.execute("SELECT count(*) FROM replan_turns").fetchone()[0] == 1 + bool(
            case.reserve
        )
        assert c.execute("SELECT count(*) FROM chapters").fetchone()[0] == 1
        assert not c.execute("SELECT 1 FROM chapter_impacts").fetchone()

    gate.db.read(verify)
    with pytest.raises(ValueError):
        worker(gate, replace(case, lines=case.lines[:1])).schedule()
    gate.db.write(
        lambda c: c.execute("UPDATE replan_turns SET selected=? WHERE step=2", ("0" * 64,)).rowcount
    )
    with pytest.raises(ValueError, match="changed_replan_turn"):
        w.result()


def test_case_N10_an_uneditable_neighbor_cannot_be_promoted(replan_case):
    gate, case = replan_case
    prior, other = case.lines[:2]
    assert not other.editable
    forged = replace(case, lines=(prior, replace(other, editable=True)))
    with pytest.raises(ValueError, match="changed_replan_case"):
        worker(gate, forged).schedule()
    assert not gate.db.read(lambda c: c.execute("SELECT 1 FROM replan_turns").fetchone())


@pytest.fixture
def adjacent(monkeypatch):
    from tests import test_candidate_extract as extract
    from tests import test_impact_loss as inputs

    reply = extract.answer
    monkeypatch.setattr(extract, "answer", lambda *items: reply(*items, coverage=(1, 2)))
    line = "沈禾想起许川早年的规矩，便收回伸出去的手。"
    monkeypatch.setattr(inputs, "LINE", inputs.LINE + "\n" + line)
    return line


def test_case_N10_only_the_selected_original_passage_reaches_f01(adjacent, replan_case, approved):
    gate, case = replan_case
    w = worker(gate, case)
    assert w.schedule() == "B03"
    assert adjacent not in w.gateway.prepare(w.job()).compiled.user
    asked = dict(
        决定="回读原段",
        条目=[dict(材料编号="M1", 起段偏移=0, 止段偏移=1, 疑点=case.question, 用途="核后续选择")],
    )
    assert dispatch(gate, case, approved[1], asked) is None
    resumed = worker(gate, case)
    assert resumed.schedule() == "F01"
    job = resumed.job()
    assert adjacent in resumed.gateway.prepare(job).compiled.user
    answer = propose(case)
    answer["下一章能否依原案开始"] = "是"
    result = dispatch(gate, case, approved[1], answer)
    assert tuple(q.quote for q in result.extra) == (adjacent,)
    assert result == w.result() and not result.ready
    assert gate.db.read(lambda c: graph.head(c, gate.book)) == case.snapshot


def test_case_N10_suspected_bad_read_is_sent_to_correction_not_published(replan_case, approved):
    from novel.memory.correction import prepare as verify
    from tests.test_replan_protocol import answer

    gate, case = replan_case
    service = worker(gate, case)
    assert service.schedule() == "F01"
    data = answer(case)
    suspect = data["逐项核对"][0]
    suspect["判定"] = "记忆误读"
    suspect["处置"].pop("复核项")
    suspect["处置"].update(类型="更正", 更正处="此处只是暂交，请核实是否误记为所有权转移。")
    draft = dispatch(gate, case, approved[1], data)
    assert not draft.changes and draft.pending and not draft.ready
    (doubt,) = draft.referrals
    check = gate.db.read(lambda c: verify(c, gate.store, case.snapshot, doubt))
    assert check.events[0].event == case.lines[0].event_ids[0]
    assert not gate.db.read(lambda c: c.execute("SELECT 1 FROM chapter_impacts").fetchone())
