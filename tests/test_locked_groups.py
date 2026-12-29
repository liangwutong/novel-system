"""N01. Actual day and reader position survive the signed handoff, publication and restart."""

import pytest

from novel.commit.publish import Publisher
from novel.memory import continuity
from novel.memory.replay import Replay
from novel.memory.search.model import Visible
from tests.test_preflight_grouped import approved as approved
from tests.test_preflight_grouped import base as base
from tests.test_preflight_grouped import closing as closing
from tests.test_preflight_grouped import comparison_for as comparison_for
from tests.test_preflight_grouped import end as end
from tests.test_preflight_grouped import fixture as fixture
from tests.test_preflight_grouped import grouped_gate as grouped_gate
from tests.test_preflight_grouped import grouped_passed as grouped_passed
from tests.test_preflight_grouped import library as library
from tests.test_preflight_grouped import opened as opened
from tests.test_preflight_grouped import ready as ready
from tests.test_preflight_grouped import released as released
from tests.test_preflight_grouped import source as source
from tests.test_preflight_grouped import two as two

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("two", ["shift"], indirect=True)
def test_case_N01_lock_and_recover_time_cut_at_actual_paragraph(grouped_gate):
    gate = grouped_gate
    request = gate.prepare("分场时间").request
    assert request.payload["time_start"] == 4
    publisher = Publisher(gate)
    locked = publisher.submit(request)
    restored = Replay(gate.service, gate.store).resume()
    assert restored.receipt == publisher.submit(request) == locked
    page = restored.frames[-1]
    assert page.request.payload["time_start"] == 4
    assert page.request.payload["scene_days"] == ((3, 1), (4, 2))


def test_case_N01_lock_and_recover_day_of_each_result_not_the_first_call(grouped_gate):
    gate = grouped_gate
    req = gate.prepare("分场记忆").request
    publisher = Publisher(gate)
    locked = publisher.submit(req)
    assert publisher.submit(req) == locked
    replay = Replay(gate.service, gate.store)
    resumed = replay.resume()
    assert resumed.receipt == locked and resumed.stage == "F05"
    s = locked.actual
    early = replay.project(s, day=1)
    now = replay.project(s, day=2)
    assert [e.position[1] for e in early.events] == [1, 2, 3]
    assert [(e.position[1], e.moment) for e in now.events] == [(1, 1), (2, 1), (3, 1), (4, 2)]
    assert req.payload["scene_days"] == ((3, 1), (4, 2))
    assert now.view.amount("实体2", "持有", "实体3") == 1
    assert now.view.amount("实体2", "持有", "实体1") == 0
    partial = replay.project(s, day=2, cutoff=(1, 4, 1))
    assert [e.position[1] for e in partial.events] == [1, 2, 3]
    diary = gate.db.read(lambda c: continuity.read(c, gate.store, s, day=2))

    def visible(day):
        news = continuity.News(1, Visible((1, 4), day, 2))
        return diary.visible(1, news=(news,)).news

    assert not visible(1) and "开船吗" in visible(2)[0].quote
    assert not gate.db.read(
        lambda c: c.execute("SELECT 1 FROM chapter_locks WHERE moment IS NOT NULL").fetchone()
    )
