"""E14: match the old volume's result by plan, occurrence, witness, item and receipt."""

import pytest

from novel.workflow import graph
from tests import test_planning_volume as samples
from tests.test_continue_chain import approved as approved
from tests.test_continue_chain import assigned as assigned
from tests.test_continue_chain import base as base
from tests.test_continue_chain import comparison_for as comparison_for
from tests.test_continue_chain import complete
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import fixture as fixture
from tests.test_continue_chain import library as library
from tests.test_continue_chain import next_plan as next_plan
from tests.test_continue_chain import opened as opened
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import planned as planned
from tests.test_continue_chain import ready as ready
from tests.test_continue_chain import released as released
from tests.test_continue_chain import second_checked as second_checked
from tests.test_continue_chain import second_draft as second_draft
from tests.test_continue_chain import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("linked", "released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


@pytest.fixture
def linked(monkeypatch, request):
    original = samples.draft

    def story(opened, count=1, *, prep=False):
        p = original(opened, count, prep=prep)
        if prep and count >= 3:
            for ch in (2, 3):
                if count == 4 and ch == 2:
                    # After roll only chapter two's proved condition is discharged.
                    continue
                action = p["近期行动"][ch - 1]["有序行动"][0]
                action["前提"] = [[dict(引用=f"结果:查验{ch - 1}:1", 条件="无")]]
                if request.param == "wrong" and ch == 2:
                    action["执行者"] = ["拟议人物:许川"]
        return p

    monkeypatch.setattr(samples, "draft", story)


@pytest.mark.parametrize("linked", ["received"], indirect=True)
def test_case_E14_proved_result_survives_rolling_and_untrimmed_graph(
    second_draft, second_checked, opened, library
):
    from novel.planning.chapter import continuation

    frames = complete(opened, second_draft, second_checked, library)
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    for previous, following in zip(frames[:-1], frames[1:], strict=True):
        next_snapshot = following.request.expected
        cue = svc.db.read(
            lambda c, s=next_snapshot, r=previous.receipt: continuation.read(c, store, s, r)
        )
        assert cue.pin.quote == f"查清{previous.chapter}号船"
        assert cue.reference == f"结果:查验{previous.chapter}:1"
        assert cue.users == (f"查验{following.chapter}",)
        assert following.request.payload["parent_receipt"] == previous.receipt


@pytest.mark.parametrize("linked", ["wrong"], indirect=True)
def test_case_E14_new_actor_cannot_inherit_another_person_observation(first_lock, opened):
    from novel.workflow.continue_book import advance

    _, (_, (_, svc, store, _), gateway, _), _, _ = opened
    result = advance(gateway, store, first_lock.receipt_id)
    assert not result.successors
    row = svc.db.read(lambda c: graph.current(c, svc.book, first_lock.successors[0]))
    assert row["state"] == "blocked" and row["reason"] == "missing_direct_result"
