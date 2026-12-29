"""D02: the same fixed, synthetic mandate under a smaller responsibility window."""

from dataclasses import replace
from datetime import timedelta

import pytest

from novel.bootstrap.database import book_database
from novel.gateway.budget import Wait
from novel.gateway.budget.window import FlashWindow
from novel.gateway.dispatch import DispatchError
from ops import story_baseline as baseline
from ops import story_planning
from tests.test_story_baseline import frames
from tests.test_story_baseline import road as road

pytestmark = pytest.mark.offline


def split_frames():
    previous = frames()
    yield previous[0]
    for mode, batch in previous[1:6]:
        for cover in batch["段落覆盖"]:
            items = [batch["条目"][i - 1] for i in cover["条目序号"]]
            local = list(range(1, len(items) + 1))
            yield (
                mode,
                dict(
                    条目=[dict(item, 局部序号=n) for item, n in zip(items, local, strict=True)],
                    段落覆盖=[dict(cover, 条目序号=local)],
                    待回查=[],
                ),
            )
    yield from previous[6:]


@pytest.mark.parametrize("guided", [False, True])
def test_case_D02_single_paragraph_reading_keeps_both_runs_and_completes_intake(road, guided):
    cfg, meter, tape = road
    group = {"guided": guided, "single": not guided}
    initial = baseline.run(cfg, meter, replay=tape)
    if guided:
        previous = baseline.run(cfg, meter, replay=tape, single=True)
    tape.frames = list(split_frames())

    def run(through):
        return baseline.run(cfg, meter, replay=tape, send=True, through=through, **group)

    with pytest.raises(PermissionError, match="recovery_scope"):
        run("replace-first")
    assert not tape.calls
    first = run("first")
    assert first["book"] != initial["book"] and first["outline"] == initial["outline"]
    assert first["batches_done"] == 1 and first["batches_total"] == 10
    assert ("引用整句" in tape.calls[1][1]) is guided
    if guided:
        assert first["book"] != previous["book"]
        assert baseline.run(cfg, meter, replay=tape, single=True) == previous
    assert run("first") == first and len(tape.calls) == 2
    assert baseline.run(cfg, meter, replay=tape) == initial
    # Instantaneous replay reaches the real rolling limit. Resume only pending work.
    with pytest.raises(Wait, match="rolling") as wait:
        run("I01")
    pause = baseline.run(cfg, meter, replay=tape, **group)
    assert 1 < pause["batches_done"] < 10
    assert len(tape.calls) == pause["attempts"] == pause["batches_done"] + 1
    tape.runtime.clock.seconds += wait.value.seconds + 1
    result = run("I01")
    assert len(tape.calls) == result["attempts"] == 11
    assert result["candidates"] == 11 and result["batches_done"] == 10
    if guided:
        for n, (key, msg) in enumerate(tape.calls[1:], 1):
            assert key == ("I01", "main")
            assert f"本次只登记责任段号{n}。" in msg
            assert "不为示例构造关系" in msg
            assert baseline.ROAD.text().splitlines()[n - 1] in msg
    with book_database(cfg, result["book"]) as db:
        assert db.read(
            lambda c: [
                tuple(r)
                for r in c.execute("SELECT first_no,last_no FROM extract_batches ORDER BY batch")
            ]
        ) == [(i, i) for i in range(1, 11)]
    tape.runtime.clock.seconds += 65
    done = run("D06")
    assert done["stage"] == "D06" and done["book"] == result["book"] and not tape.frames
    assert done["charged_nanoyuan"] == meter.ledger.balance(done["book"]).settled > 0
    now = tape.runtime.clock.utc_now()
    status = story_planning.run(
        cfg,
        replace(meter, flash_window=FlashWindow(now, now + timedelta(days=30))),
        replay=tape,
        **group,
    )
    assert status["stage"] == "D06" and status["book"] == done["book"]
    assert len(tape.calls) == done["attempts"]


@pytest.mark.parametrize("fault", ["quote", "coverage", "shape"])
def test_case_D02_guided_rejection_identifies_boundary_without_returning_text(road, fault):
    cfg, meter, tape = road
    probe, frame, *_ = split_frames()
    mode, data = frame
    if fault == "quote":
        data["条目"][0]["段号与原句"][0]["原句"] = "不得出现在诊断中。"
    elif fault == "coverage":
        data["段落覆盖"][0]["条目序号"] = []
    else:
        data["额外字段"] = "不得出现在诊断中。"
    tape.frames = [probe, (mode, data), (mode, data)]
    with pytest.raises(PermissionError, match="recovery_scope"):
        baseline.run(cfg, meter, replay=tape, guided=True, single=True, send=True)
    assert not tape.calls
    with pytest.raises(DispatchError, match="schema_error") as caught:
        baseline.run(cfg, meter, replay=tape, guided=True, through="first", send=True)
    assert (
        caught.value.diagnostic
        == {"quote": "citation_boundary", "coverage": "coverage_mismatch", "shape": "extra_field"}[
            fault
        ]
    )
    assert not tape.frames
    status = baseline.run(cfg, meter, replay=tape, guided=True)
    assert status["batches_done"] == 0 and status["attempts"] == 3
    with pytest.raises(DispatchError, match="extraction_rejected"):
        baseline.run(cfg, meter, replay=tape, guided=True, through="first", send=True)
    assert len(tape.calls) == 3
