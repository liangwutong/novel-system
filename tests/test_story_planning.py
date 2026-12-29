"""One metered replay per submitted stage, actual local C08. Never call a model service."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.gateway.budget.window import FlashWindow
from novel.memory.opening import planning
from novel.workflow import graph
from ops import story_baseline as baseline
from ops import story_planning as entry
from ops.reading_cases import Commission
from tests import test_story_intake as script
from tests.test_story_baseline import road as road

pytestmark = pytest.mark.offline


def test_case_D12_staged_long_serial_planning_reopens_without_duplicate_calls(road, monkeypatch):
    cfg, meter, tape = road
    now = tape.runtime.clock.utc_now()
    meter = replace(meter, flash_window=FlashWindow(now, now + timedelta(days=30)))
    # The sealed fixture has a deferred delivery in a later volume.
    story = Commission("第三人称限知，跟随沈禾", script.FIRST + script.SECOND, script.book.QUOTE)
    monkeypatch.setattr(baseline, "ROAD_VIEWPOINT", story.viewpoint)
    monkeypatch.setattr(baseline, "ROAD", story)
    monkeypatch.setattr(baseline, "ORIGINAL", story.digest())

    def run(through):
        return entry.run(cfg, meter, replay=tape, send=True, through=through)

    with pytest.raises(PermissionError, match="D06_required"):
        run("D09")
    assert not tape.calls
    job = baseline.run(cfg, meter, replay=tape)
    book = job["book"]
    store = book_store(cfg, book)
    probe = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
    with book_database(cfg, book) as db:
        service = entry.LeaseService(db, tape.runtime)
        expected = script.Script(cfg, service)
        script.commission(expected)
        tape.frames = [
            (("W01", "main"), {"条目": [{"范围": "件1", "决定": "可发送"}]}),
            (("I01", "main"), expected.queue.popleft()[1]),
            (("P07", "main"), probe),
        ] + [(mode, body) for mode, body, _ in expected.queue]
        assert baseline.run(cfg, meter, replay=tape, send=True)["stage"] == "D06"
        snapshot = db.read(lambda c: graph.head(c, book))
        assert db.read(lambda c: planning(c, snapshot).receipt)
        data = script.volume.draft(
            (None, (None, (cfg, service, store, None), None, snapshot), None, None), 3, prep=True
        )
    direction = script.book.plan()
    v = direction["分卷草案"][0]
    v.update(末章=300, 篇幅=750000)
    later = deepcopy(v)
    later.update(首章=301, 末章=600)
    later["关键行动"][0]["最迟核对处"] = "第600章"
    v.update(关键行动=[], 交接="到约定渡口")
    direction["分卷草案"].append(later)
    direction["要求落实表"][0].update(起章=600, 止章=600, 准备章位=[2])
    tape.runtime.clock.seconds += 65
    tape.frames = [
        (("P01", "main"), probe),
        (("P02", "book"), probe),
        (("P01", "main"), direction),
        (("P02", "book"), script.book.review()),
    ]
    info = run("D09")
    assert info["volumes"] == 2 and info["stage"] == "D09" and not tape.frames
    assert run("D09") == info
    assert "1500000" in tape.calls[-2][1] and "长篇" in tape.calls[-2][1]
    tape.frames = [
        (("P03", "main"), probe),
        (("P03", "main"), data),
        (("P02", "volume"), script.volume.review(data)),
    ]
    info = run("D10")
    assert info["volume"] == 1 and info["stage"] == "D10" and not tape.frames
    plan = script.one.proposal((data,))
    tape.frames = [(("P07", "main"), plan), (("P02", "chapter"), script.one.report(plan))]
    info = run("D12")
    assert info["chapter"] == 1 and info["next_role"] == "P08" and not info["terminal"]
    assert run("D12") == info and not tape.frames
    assert "长篇" in tape.calls[-2][1]
    assert all("罗峥" not in msg for _, msg in tape.calls)
    assert all("柏砚" not in msg and "井沿" not in msg for _, msg in tape.calls)
    assert info["attempts"] == len(tape.calls)
