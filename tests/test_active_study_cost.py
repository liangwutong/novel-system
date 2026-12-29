"""T07. Reconcile both current tariffs and probes against an interrupted replay."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from novel.bootstrap.database import book_database, catalog_database
from novel.gateway.budget import (
    Accounting,
    BudgetError,
    DeepSeekWindow,
    FlashWindow,
    Ledger,
    Limits,
    Reservation,
    deepseek_policy,
    flash_policy,
)
from novel.prompts.routes import FLASH, PRO
from ops import annotation, study_cost
from tests.test_active_intake import commission as commission
from tests.test_flash_wire import METER
from tests.test_gateway_approval import ALLOW, digest
from tests.test_library_scenes import mark, piece
from tests.test_provider_response import event

pytestmark = pytest.mark.offline


def test_case_T07_active_study_reconciles_probes_and_holds(commission):
    cfg, rt, _ = commission
    start = rt.clock.utc_now()
    window = DeepSeekWindow(start, start + timedelta(days=30), limit_fen=7000, report_fen=6000)
    sample = annotation.prepare(cfg, window, rt.clock.utc_now, edition="night")
    batch = sample.batches[0]
    lines = [sample.reader.package.read(sample.grant.catalog, w).quote for w in batch.slices]
    scene = piece(lines[0])
    scene["尾"] = mark(lines[-1], len(lines))
    probes, summaries = [], []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            model = json.loads(envelope["body"])["model"]
            card = envelope["locator"]["card"]
            rt.clock.seconds += 4
            if envelope["context"]["purpose"] == "probe":
                probes.append(model)
                value = {
                    "W01": {"条目": [ALLOW]},
                    "B03": {"决定": "继续"},
                }.get(card, {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"})
            else:
                assert card == "L01" and model == FLASH
                summaries.append(card)
                if len(summaries) > 1:
                    raise TimeoutError
                value = {"场景": [scene], "待辨": []}
            row = event(model, json.dumps(value), "stop", stream=False, usage=METER)
            return (json.dumps(row | {"id": fingerprint[:16]}).encode(),)

    limits = Limits(50, 2000000, 100, 4000000)
    with catalog_database(cfg) as cat:
        policies = tuple(deepseek_policy(m, limits, limits) for m in (PRO, FLASH))
        meter = Accounting(Ledger(cat, rt), policies, flash_window=window)
        with pytest.raises(TimeoutError):
            annotation.annotate(
                sample,
                cfg,
                meter,
                receivers=annotation.RECEIVERS,
                replay=Tape(),
                send=True,
                through="L02",
            )
        assert set(probes) == {FLASH, PRO} and len(summaries) == 2
        # A hold for another workspace affects the balance only.
        other = Reservation("other", "pending", "b" * 64, 1, 1000, 1000, 500, 0)
        rt.clock.seconds += 600
        meter.ledger.reserve(policies[1], other)
        meter.ledger.unknown(other)
        usage = annotation.usage(meter, sample.book)
        with book_database(cfg, sample.book) as db:
            work = study_cost.Sample(db, (batch,))

            def read(account=meter):
                return study_cost.measure_deepseek(account, [work], writing_fen=500)

            report = read()
            assert report == read() and not report["archive_only"] and not report["complete"]
            assert report["roles"]["T10"] == report["parts"]["probes"]
            assert report["roles"]["T10"]["attempts"] == len(probes)
            assert report["roles"]["L01"] == report["parts"]["characters"]
            assert report["roles"]["L01"]["settled_calls"] == 1
            assert report["total"]["pending"] == 1 and report["total"]["prompt_tokens"] is None
            assert report["balance"]["held"] > report["total"]["held"] > 0
            for model in (FLASH, PRO):
                stats = report["models"][model]
                assert stats["attempts"] == usage[model]["calls"]
                assert stats["settled"] == usage[model]["charged"] > 0
                assert stats["held"] == usage[model]["held"]
            # Replay can have a real accounting snapshot but no granted spending window.
            local = read(replace(meter, flash_window=None))
            assert local["total"] == report["total"]
            assert local["balance"]["remaining"] is local["available"] is None
            legacy = replace(
                meter,
                policies=(flash_policy(limits, limits),),
                flash_window=FlashWindow(start, window.end),
            )
            with pytest.raises(BudgetError, match="study_plan"):
                study_cost.measure(legacy, [work], writing_fen=500)
            with pytest.raises(BudgetError, match="study_scope"):
                study_cost.measure(meter, [work], writing_fen=500)
            with pytest.raises(BudgetError, match="study_scope"):
                read(replace(meter, policies=(policies[1],)))
            with pytest.raises(BudgetError, match="study_archive"):
                study_cost.estimate(report, characters=100, books=1, volumes=1, crossings=0)

            # A missing unknown entry cannot be reconciled to a free request.
            cat.write(
                lambda c: (
                    c.execute(
                        "DELETE FROM model_attempts WHERE book=? AND state='unknown'",
                        (sample.book,),
                    ).rowcount
                )
            )
            with pytest.raises(BudgetError, match="study_reservation"):
                read()
