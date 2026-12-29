"""A later dispatch on the same P03 must not alter a past plan snapshot."""

import pytest

from novel.planning import volume
from novel.workflow.continue_book import advance
from tests import test_planning_book as parent
from tests.test_switch_flow import approved as approved
from tests.test_switch_flow import assigned as assigned
from tests.test_switch_flow import base as base
from tests.test_switch_flow import comparison_for as comparison_for
from tests.test_switch_flow import decide
from tests.test_switch_flow import first_lock as first_lock
from tests.test_switch_flow import fixture as fixture
from tests.test_switch_flow import library as library
from tests.test_switch_flow import opened as opened
from tests.test_switch_flow import ordinary_first as ordinary_first
from tests.test_switch_flow import planned as planned
from tests.test_switch_flow import provisional as provisional
from tests.test_switch_flow import ready as ready
from tests.test_switch_flow import released as released
from tests.test_switch_flow import replan_case as replan_case
from tests.test_switch_flow import source as source
from tests.test_switch_flow import window_plan as window_plan

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("short_window", "released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


@pytest.fixture
def short_window(monkeypatch):
    original = parent.send

    def send(root, role, mode, raw, **kwargs):
        if role == "P01":
            a, b = raw["分卷草案"]
            a["末章"] = 3
            b["首章"] = 4
        return original(root, role, mode, raw, **kwargs)

    monkeypatch.setattr(parent, "send", send)


def test_case_N11_new_cursor_is_invisible_before_switch(provisional, opened, approved):
    gate, case, draft = provisional

    def read(s):
        return gate.db.read(lambda c: volume.results(c, s))

    before = read(case.snapshot)
    assert before.window == (1, 2, 3)
    receipt = decide(provisional, opened, approved).adopt()
    carry = advance(gate.release.gateway, gate.store, case.lock)
    after = read(receipt.actual)
    assert after.window == (2, 3) and carry.successors == (after.task,)
    old = read(case.snapshot)
    assert (
        old.task == before.task and old.window == before.window and old.proposal == before.proposal
    )
