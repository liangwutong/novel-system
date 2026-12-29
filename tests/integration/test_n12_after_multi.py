"""N12. A locked assembly may only lend a witnessed result from its final unit."""

import pytest

from tests.continuation_fixtures import line
from tests.integration.test_n12_multiscene import multiscene
from tests.test_volume_boundary import approved as approved
from tests.test_volume_boundary import assigned as assigned
from tests.test_volume_boundary import base as base
from tests.test_volume_boundary import comparison_for as comparison_for
from tests.test_volume_boundary import first_lock as first_lock
from tests.test_volume_boundary import fixture as fixture
from tests.test_volume_boundary import library as library
from tests.test_volume_boundary import opened as opened
from tests.test_volume_boundary import ordinary_first as ordinary_first
from tests.test_volume_boundary import planned as planned
from tests.test_volume_boundary import ready as ready
from tests.test_volume_boundary import released as released
from tests.test_volume_boundary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_N12_next_chapter_starts_at_witnessed_end_of_assembly(first_lock, opened, library):
    run, script, _ = multiscene(first_lock, opened, library, split=False)
    state = run.run(through=3, boundary=True)
    assert state.snapshot.last_chapter == 3 and not script.queue
    assert state.frames[1].version.locate(1, line(2)).unique().quote == line(2)
    assert state.frames[2].version.locate(1, line(3)).unique().quote == line(3)
    key, message, _ = script.calls[-3]
    assert key == ("W04", "main") and "查清2号船" in message
    assert run.run(through=3, boundary=True).receipt == state.receipt


def test_case_N12_bystander_cannot_inherit_first_scene_witness(first_lock, opened, library):
    run, script, after = multiscene(first_lock, opened, library, split=True)
    # The private locator belongs to the planner. Returning to Shen requires a
    # fresh scene. No private quote is inherited through the bystander's turn.
    script.queue[13][1]["起点原句"][0]["原句"] = after
    for n in (13, 14):
        key, data, _ = script.queue[n]
        script.queue[n] = (key, data, (after,))
    start = "从沈禾此刻可见的现场接起。"
    task = start + "沈禾用原账册当着许川的面查验名册，查清3号船，写到目送渡船。"
    script.queue[15] = (("P08", "main"), dict(给主笔的任务=task), (start,))
    script.queue[17] = (("W04", "main"), line(3), (start,))
    state = run.run(through=3, boundary=True)
    assert state.snapshot.last_chapter == 3 and not script.queue
    assert state.frames[1].version.locate(2, after).unique().quote == after
    for role in ("P08", "W04"):
        received = [m for (card, _), m, _ in script.calls if card == role][-1]
        assert after not in received and "查清2号船" not in received and start in received
    assert run.run(through=3, boundary=True).receipt == state.receipt
