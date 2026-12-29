"""N12. A non-final volume closes on its actual last lock, before an F02 reply exists."""

import pytest

from novel.workflow import graph
from novel.workflow.continue_book import advance
from tests import test_continue_runner as runner
from tests.test_continue_runner import approved as approved
from tests.test_continue_runner import assigned as assigned
from tests.test_continue_runner import base as base
from tests.test_continue_runner import comparison_for as comparison_for
from tests.test_continue_runner import first_lock as first_lock
from tests.test_continue_runner import fixture as fixture
from tests.test_continue_runner import library as library
from tests.test_continue_runner import opened as opened
from tests.test_continue_runner import ordinary_first as ordinary_first
from tests.test_continue_runner import planned as planned
from tests.test_continue_runner import ready as ready
from tests.test_continue_runner import released as released
from tests.test_continue_runner import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]

LAST = "沈禾将原账册摊在膝头，照许川指的那处水印查清4号船，船尾已过了渡口。"


def story(opened, first_lock, library):
    run, script = runner.story(opened, first_lock, library)
    data = runner.volume.draft(opened, 4, prep=True)
    plan = runner.drafting.proposal((data,))
    origin = "查清3号船"
    unit = data["近期行动"][-1]["有序行动"][0]
    plan.update(
        起点原句=[dict(材料号="Z1", 原句=origin)],
        当章作用="查验第四条记录。",
        必要结果及依据=[dict(unit, 依据=["A1", "M1"])],
    )
    plan["场次与候选材料编号"][0]["候选材料号"].append("Z1")
    reply = runner.drafting.report(plan)
    reply["处理范围"]["适用范围"] = "第4章"
    script.expect("P07", "main", plan, "Z1", origin)
    script.expect("P02", "chapter", reply, "Z1", origin)
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从查清3号船接上，让沈禾拿原账册当着许川查验名册，查清4号船，写到目送渡船。"
        ),
        origin,
    )
    script.expect("W01", "main", runner.public.PASS)
    script.expect("W04", "main", LAST, origin)
    event = runner.action(LAST, "沈禾", "原账册", "查验", "已查清", "查清4号船")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="查清4号船")]
    script.expect("V01", "main", runner.flow.pickup.answer(event), LAST)
    script.expect("V02", "compare", None)
    return run, script


def test_case_N12_finish_volume_once_at_requested_limit(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    prior = run.run(through=3)
    assert prior.snapshot.last_chapter == 3 and prior.stage == "impact"
    calls = len(script.calls)
    state = run.run(through=4, boundary=True)
    assert state.stage == "F02" and state.snapshot.last_chapter == 4
    assert not script.queue and [key[0] for key, _, _ in script.calls[calls:]] == [
        "P07",
        "P02",
        "P08",
        "W01",
        "W04",
        "V01",
        "V02",
    ]
    assert state.frames[-1].version.locate(1, LAST).unique().quote == LAST
    assert not state.frames[-1].terminal
    task = run.service.db.read(lambda c: graph.current(c, run.service.book, state.task))
    assert (task["acceptance"], task["chapter"], task["state"], task["snapshot_id"]) == (
        "F02",
        4,
        "ready",
        state.snapshot.snapshot_id,
    )
    assert advance(run.gateway, run.store, state.receipt.receipt_id, boundary=True).successors == (
        state.task,
    )
    assert run.run(boundary=True).task == state.task
    assert (
        run.service.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM tasks WHERE acceptance='F02' OR chapter>4 OR acceptance='F05'"
            ).fetchone()[0]
        )
        == 1
    )


def test_case_N12_missing_locked_result_after_interruption_stops_before_handoff(
    first_lock,
    opened,
    library,
):
    from novel.core.runtime import Phase

    run, script = story(opened, first_lock, library)
    run.run(through=3)
    clock = opened[1][1][3]

    def interrupt(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "lock":
            raise RuntimeError("ack_lost")

    clock.pause = interrupt
    with pytest.raises(RuntimeError, match="ack_lost"):
        run.run(boundary=True)
    clock.pause = lambda _: None
    state = run.replay.resume()
    assert state.snapshot.last_chapter == 4 and state.stage == "impact" and not script.queue
    with pytest.raises(ValueError, match="wrong_lock"):
        advance(run.gateway, run.store, first_lock.receipt_id, boundary=True)
    db = run.service.db
    assert db.write(
        lambda c: c.execute("DELETE FROM chapter_result_events WHERE chapter=4").rowcount
    )
    blocked = run.run(boundary=True)
    assert blocked.stage == "impact" and blocked.task == state.task
    assert (
        db.read(lambda c: graph.current(c, run.service.book, blocked.task)["reason"])
        == "changed_result_links"
    )
    assert not db.read(
        lambda c: c.execute("SELECT 1 FROM tasks WHERE acceptance='F02' OR chapter>4").fetchone()
    )
