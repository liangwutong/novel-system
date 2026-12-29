"""N10. A genuine change of custody vs an unaltered ordinary first lock."""

import pytest

from novel.core.material import Domain
from tests import test_candidate_extract as pickup
from tests import test_impact_loss as sample
from tests.test_continue_window import ordinary_first as kept_first  # noqa: F401
from tests.test_impact_loss import LINE, RECEIVED
from tests.test_impact_loss import approved as approved
from tests.test_impact_loss import assigned as assigned
from tests.test_impact_loss import base as base
from tests.test_impact_loss import comparison_for as comparison_for
from tests.test_impact_loss import first_lock as first_lock
from tests.test_impact_loss import fixture as fixture
from tests.test_impact_loss import library as library
from tests.test_impact_loss import opened as opened
from tests.test_impact_loss import ordinary_first as lost_first  # noqa: F401
from tests.test_impact_loss import planned as changed_plan  # noqa: F401
from tests.test_impact_loss import ready as ready
from tests.test_impact_loss import released as released
from tests.test_impact_loss import source as source
from tests.test_impact_loss import window_plan as window_plan
from tests.test_planning_book import QUOTE

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


@pytest.fixture
def waiting_actor():
    return None


@pytest.fixture
def planned(request, changed, monkeypatch, waiting_actor):
    if changed:
        data = sample.window(request.getfixturevalue("opened"))
        second = data["近期行动"][1]["有序行动"][0]
        second["前提"].append([dict(引用="记录1", 条件="仍持有")])
        if waiting_actor:
            second["执行者"] = [f"拟议人物:{waiting_actor}"]
            second["行动"]["描述"] = f"{waiting_actor}要趁原账册还在沈禾手里查清2号船"
            second["预期结果"][0]["受众"] = ["实体1"]
            second["可改范围"]["保留边界"] = f"{waiting_actor}查清2号船"
        monkeypatch.setattr(sample, "window", lambda *_: data)
    return request.getfixturevalue("changed_plan" if changed else "window_plan")


@pytest.fixture
def ordinary_first(request, changed, monkeypatch):
    if changed:
        monkeypatch.setattr(sample, "LINE", LINE + "\n沈禾转身下了桥。")
        base = pickup.answer
        monkeypatch.setattr(pickup, "answer", lambda *items: base(*items, coverage=(1, 2)))
    return request.getfixturevalue("lost_first" if changed else "kept_first")


@pytest.mark.parametrize("changed", [False, True])
def test_case_N10_only_true_loss_changes_a_waiting_method(first_lock, opened, changed):
    from novel.memory.continuity import read
    from novel.planning.replan.materials import prepare

    _, (_, (_, svc, store, _), _, _), _, _ = opened
    s, lock = first_lock.actual, first_lock.receipt_id

    def run(receipt):
        return svc.db.read(lambda c: prepare(c, store, s, receipt))

    with pytest.raises(ValueError, match="wrong_parent_receipt"):
        run("999999")
    case = run(lock)
    if not changed:
        assert case is None
        return

    assert case.snapshot == s and case.lock == lock and case.root == first_lock.successors[0]
    assert case.key == run(lock).key
    from dataclasses import replace

    from novel.planning.replan.protocol import blocks

    assert "已发生" in case.scale and "待展开" in case.scale and "全书实收" in case.scale
    assert "不据此凑字" in case.scale and "叙事规模" in blocks(case)[0].text
    assert case.key != replace(case, scale="").key
    change, keep = case.lines
    assert change.action.行动.简称 == "查验2" and change.status == "前提失效"
    assert change.deadline == 2 and change.editable and not change.cancelled_allowed
    assert change.requirements == (3,)
    assert len(change.reasons) == 2 and "仍持有" in change.reasons[1]
    assert any("记录1" in x and "后续交接已改变持有者" in x for x in change.reasons)
    assert [q.quote for q in change.proof] == [RECEIVED]
    chain = svc.db.read(lambda c: read(c, store, s, receipt=lock))
    event = next(e for e in chain.projection.events if e.row.source.quote == RECEIVED)
    assert change.event_ids == (event.event,) and not keep.event_ids
    assert change.neighbors == (keep.key,)
    assert keep.action.行动.简称 == "查验3" and keep.status == "仍可用" and not keep.editable
    assert not keep.proof and keep.reasons
    assert [(i, a, z, q.quote) for i, a, z, q in case.mandates] == [(3, 5, 5, QUOTE)]
    assert all(q.source.domain == Domain.COMMISSION for *_, q in case.mandates)
    assert [q.quote for q in case.initial] == [LINE]
    assert [q.quote for q in case.reserve] == ["沈禾转身下了桥。"]
    assert all(q.source.domain == Domain.FINAL for q in (*case.initial, *case.reserve))
    assert case.subject == "沈禾" and "查验2" in case.question


@pytest.mark.parametrize("changed", [True])
@pytest.mark.parametrize("waiting_actor", ["许川", "邱掌柜"])
def test_case_N10_locked_recipient_as_planned_actor_needs_an_effective_identity(
    first_lock, opened, waiting_actor
):
    from novel.memory.continuity import read
    from novel.planning.replan import lookup, prepare
    from tests.test_replan_lookup import read as request_passage

    _, (_, (_, svc, store, _), _, _), _, _ = opened
    snapshot, receipt = first_lock.actual, first_lock.receipt_id

    def reopen(c):
        return prepare(c, store, snapshot, receipt)

    case = svc.db.read(reopen)
    chain = svc.db.read(lambda c: read(c, store, snapshot, receipt=receipt))
    key = f"拟议人物:{waiting_actor}"
    assert case.lines[0].action.执行者 == [key]
    assert case.key == svc.db.read(reopen).key
    assert [q.quote for q in case.initial] == [LINE]
    if waiting_actor == "许川":
        assert (
            chain.entity(key) and chain.holding(2, chain.entity(key)).row.source.quote == RECEIVED
        )
        assert case.subject == waiting_actor
        assert [q.quote for q in case.reserve] == ["沈禾转身下了桥。"]
        blocks, _, _ = lookup.build(case)
        assert all(case.reserve[0].quote not in block.text for block in blocks)
        assert lookup.resolve(case, request_passage(case)) == case.reserve
    else:
        assert chain.entity(key) is None and not case.subject and not case.reserve
        with pytest.raises(ValueError, match="wrong_replan_lookup"):
            lookup.build(case)
