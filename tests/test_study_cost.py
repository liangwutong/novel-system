"""T07. Real metered G01–G03 workspaces, invented two-volume material, replay only."""

from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.gateway import budget
from novel.storage.sqlite import Database
from tests import test_library_processes as source
from tests import test_library_scenes as scenes
from tests.test_flash_budget import DAY

pytestmark = pytest.mark.offline


@pytest.fixture
def study(tmp_path, monkeypatch):
    from ops import study_cost as cost

    meter = None
    with ExitStack() as stack:

        def priced(cfg, service, auth, *, replay):
            nonlocal meter
            if not meter:
                db = stack.enter_context(Database(tmp_path / "meter.db", subject=cfg.subject))
                now = service.runtime.clock.utc_now()
                caps = budget.Limits(200, 10**7, 1000, 10**8)
                meter = budget.Accounting(
                    budget.Ledger(db, service.runtime),
                    (budget.flash_policy(caps, caps, holidays={DAY: False}),),
                    flash_window=budget.FlashWindow(now, now + timedelta(days=30)),
                )
            return replay_gateway(cfg, service, auth, replay=replay, accounting=meter)

        for module in (source, scenes):
            monkeypatch.setattr(module, "replay_gateway", priced)
        worker, tape, _, _ = stack.enter_context(source.source(tmp_path, monkeypatch))
        meter.ledger.runtime.clock.seconds = 3601
        sample = cost.Sample(worker.work.db, tuple(b for b, _ in worker.review.annotations))
        yield cost, meter, sample, worker, tape


def test_case_T07_study_meter_actual_attempts_retries_overhead_and_protection(study, monkeypatch):
    cost, meter, sample, worker, tape = study
    reply = source.Tape.__call__
    first = True

    def once(self, *args, **kwargs):
        nonlocal first
        if first:
            first = False
            raise budget.Unaccepted("temporary")
        return reply(self, *args, **kwargs)

    monkeypatch.setattr(source.Tape, "__call__", once)
    tape.frames = [
        (("L02", "main"), source.proposal()),
        *source.review((2, 4), kind="因果"),
        *source.review((3,), kind="当场听见"),
        (("L02", "merge"), source.summary(1, 2)),
        *source.review((1, 2)),
        (("L02", "merge"), source.summary(3, 4)),
        *source.review((3, 4)),
        (("L02", "merge"), source.summary(1, 2, 3, 4)),
        *source.review((1, 2, 3, 4)),
    ]
    with pytest.raises(budget.Wait):
        worker.run()
    meter.ledger.runtime.clock.seconds += 5
    worker.run()
    assert not tape.frames
    # The fixture fixes each unit's requested order. Production uses explicit task groups.
    tasks = sample.db.read(
        lambda c: tuple(
            r[0]
            for r in c.execute(
                "SELECT task_id FROM receipts WHERE operation='dispatch' ORDER BY receipt_id"
            )
        )
    )
    assert len(tasks) == 18
    sample = replace(
        sample,
        crossings=(tasks[4:7],),
        volumes=(tasks[9:12], tasks[12:15]),
        work=tasks[15:],
        complete=True,
    )
    # This unrelated hold reduces the project balance, never the trial's own usage.
    elsewhere = budget.Reservation("Other", "other", "b" * 64, 1, 1000, 1000, 500, 0)
    meter.ledger.reserve(meter.policies[0], elsewhere)
    meter.ledger.unknown(elsewhere)
    report = cost.measure(meter, [sample], writing_fen=1000)
    assert report == cost.measure(meter, [sample], writing_fen=1000)
    assert report["space"] == "replay" and report["complete"]
    assert all(name not in str(report) for name in (*source.TEXT, worker.work.book))
    total = report["total"]
    assert (total["attempts"], total["retries"], total["rejected"]) == (19, 1, 1)
    assert (total["prompt_tokens"], total["completion_tokens"]) == (5000, 900)
    assert total["cached_tokens"] == 18 * 64 and total["uncached_tokens"] == 5000 - 18 * 64
    assert total["settled"] == 4 * 617280 + 14 * 714560
    assert total["held"] == 0 and report["balance"]["held"] == 10_000_000
    assert report["available"] == 60_000_000_000 - total["settled"] - 10_000_000
    assert report["roles"]["L01"]["off_peak"] == 4 * 617280
    assert report["roles"]["L02"]["peak"] == 4 * 714560
    assert report["roles"]["L03"]["attempts"] == 10
    chars = sum(map(len, source.TEXT))
    assert report["units"] == dict(characters=chars, books=1, volumes=2, crossings=1)
    target = dict(characters=chars * 10, books=1, volumes=2, crossings=2)
    result = cost.estimate(report, **target)
    # L01 and two proof calls per body, three charges per extra sequence or summary.
    assert result["off_peak"] == 40 * 617280 + (20 + 2 * 3 + 3 * 3) * 357280
    assert result["peak"] == 2 * result["off_peak"] < result["peak_no_cache"]
    assert result["fits"]
    library = cost.estimate(report, **{k: v * 8 for k, v in target.items()})
    assert library["peak"] == result["peak"] * 8
    tight = cost.measure(meter, [sample], writing_fen=6999)
    assert not cost.estimate(tight, **target)["fits"]
    with pytest.raises(budget.BudgetError):
        cost.measure(meter, [sample, sample], writing_fen=500)
    with pytest.raises(budget.BudgetError):
        cost.measure(meter, [replace(sample, work=sample.volumes[0])], writing_fen=500)
    meter.ledger.db.write(
        lambda c: (
            c.execute("UPDATE model_attempts SET charged=charged+1 WHERE state='settled'").rowcount
        )
    )
    with pytest.raises(budget.BudgetError):
        cost.measure(meter, [sample], writing_fen=1000)


def test_case_T07_study_unsettled_and_missing_are_not_free_or_projected(study, monkeypatch):
    cost, meter, sample, worker, tape = study

    def fail(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(source.Tape, "__call__", fail)
    with pytest.raises(TimeoutError):
        worker.run()
    report = cost.measure(meter, [sample], writing_fen=500)
    assert not report["complete"] and report["total"]["pending"] == 1
    assert report["total"]["held"] > 0 and report["roles"]["L02"]["prompt_tokens"] is None
    with pytest.raises(budget.BudgetError):
        cost.estimate(report, characters=2000, books=1, volumes=2, crossings=1)
    meter.ledger.db.write(
        lambda c: c.execute("DELETE FROM model_attempts WHERE state='unknown'").rowcount
    )
    with pytest.raises(budget.BudgetError):
        cost.measure(meter, [sample], writing_fen=500)


def test_case_T07_study_paid_failed_reply_retained_and_no_summary_guess(study, monkeypatch):
    import json

    cost, meter, sample, worker, tape = study
    reply = source.Tape.__call__

    def fenced(self, *args, **kwargs):
        frames = reply(self, *args, **kwargs)
        if len(self.calls) != 1:
            return frames
        out = json.loads(frames[0])
        msg = out["choices"][0]["message"]
        msg["content"] = chr(96) * 3 + "json\n" + msg["content"] + "\n" + chr(96) * 3
        return (source.encode(out),)

    monkeypatch.setattr(source.Tape, "__call__", fenced)
    tape.frames = [
        (("L02", "main"), source.proposal()),
        (("L02", "main"), source.proposal()),
        *source.review((2, 4), kind="因果"),
        *source.review((3,), kind="当场听见"),
    ]
    worker.run(summaries=False)
    report = cost.measure(meter, [replace(sample, complete=True)], writing_fen=500)
    role = report["roles"]["L02"]
    assert role["attempts"] == role["settled_calls"] == 2
    assert role["retries"] == role["unselected"] == 1 and role["settled"] == 2 * 714560
    with pytest.raises(budget.BudgetError, match="study_missing_unit"):
        cost.estimate(report, characters=5000, books=1, volumes=2, crossings=3)
