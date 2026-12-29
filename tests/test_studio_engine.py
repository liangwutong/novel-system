"""Studio boundary. No network, live runtime, credentials or original ledger."""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from novel.bootstrap import intake
from novel.bootstrap.database import catalog_database
from novel.core.runtime import Phase
from novel.gateway.dispatch import Gateway
from ops.studio import engine
from tests.test_active_intake import commission as commission
from tests.test_active_unit_closing import action, flow, public
from tests.test_active_unit_closing import comparison_for as comparison_for
from tests.test_active_unit_closing import fixture as fixture
from tests.test_active_unit_closing import unit as unit

pytestmark = pytest.mark.offline


def test_case_T05_studio_default_offline_and_explicit_operations(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    monkeypatch.setattr(engine.deepseek, "session", pytest.fail)
    monkeypatch.setattr(Gateway, "_send", pytest.fail)
    book = "b" + "1" * 32
    for operation, options in (
        (engine.advance, {"stage": "I01"}),
        (engine.release, {}),
    ):
        for value in (False, None, 1, "true"):
            with pytest.raises(engine.EngineError) as error:
                operation(book, confirmed=value, **options)
            assert error.value.code == "confirmation_required"
        with pytest.raises(engine.EngineError) as error:
            operation(book, confirmed=True, **options)
        assert error.value.code == "live_disabled"
    with pytest.raises(engine.EngineError) as error:
        engine.register(
            "draft", "大纲", form="长篇", target_chars=20000, viewpoint="", output=tmp_path
        )
    assert error.value.code == "live_disabled"


@pytest.fixture
def local(commission, monkeypatch):
    cfg, runtime, _ = commission
    permit = SimpleNamespace(config=cfg, proof="1" * 64)

    @contextmanager
    def replay_only():
        with catalog_database(cfg) as catalog:
            yield permit, SimpleNamespace(ledger=SimpleNamespace(db=catalog, runtime=runtime))

    monkeypatch.setattr(engine, "_session", replay_only)
    monkeypatch.setattr(engine, "_totals", lambda *args: {"remaining": 10})
    monkeypatch.setattr(engine, "_catalog_totals", lambda *args: {"remaining": 10})
    monkeypatch.setattr(engine.deployment, "config", lambda: cfg)
    monkeypatch.setattr(engine.deployment.Permit, "read", lambda cfg: permit)
    return cfg, permit


def test_case_D01_studio_intake_release_and_reopen(local, commission, monkeypatch):
    cfg, permit = local
    _, _, foreign = commission
    with pytest.raises(engine.EngineError) as denied:
        engine.release(foreign()["book_id"], confirmed=True)
    assert denied.value.code == "not_studio_book"
    opts = dict(
        target_chars=20000,
        viewpoint="第三人称限知，跟随宁安",
        form="独立故事单元",
        output=cfg.workspace.parent / "studio" / "outputs" / "draft",
    )
    text = "宁安早晨捡到一封信，信封里只有一枚石子。"
    with pytest.raises(engine.EngineError) as error:
        engine.register("new", text, **(opts | {"output": cfg.workspace / "books"}))
    assert error.value.code == "unsafe_output"
    first = engine.register("new", text, **opts)
    book = first["book_id"]
    assert first == engine.register("new", text, **opts)
    assert first["next_stage"] == "I01" and first["stage"] == "D01"
    assert not first["released"] and not engine.read_book(book)["chapters"]
    with pytest.raises(engine.EngineError) as conflict:
        engine.register("new", text + "夜里又添一枚。", **opts)
    assert conflict.value.code == "changed_submission"
    with pytest.raises(engine.EngineError) as error:
        engine.advance(book, stage="I01", confirmed=True)
    assert error.value.code == "commission_not_released"
    opened = engine.release(book, confirmed=True)
    assert opened["released"] and opened == engine.release(book, confirmed=True)
    assert engine.inspect_book(book)["released"]
    assert "宁安" not in json.dumps(opened, ensure_ascii=False).replace(opts["viewpoint"], "")
    with pytest.raises(engine.EngineError) as stale:
        engine.advance(book, stage="E14", chapter=1, confirmed=True)
    assert stale.value.code == "stale_step"
    calls = []

    def capture(checked, meter, **options):
        assert checked is cfg
        calls.append(options)
        return {"stage": "D02_pending", "remaining": [1]}

    monkeypatch.setattr(engine.story_serial, "run", capture)
    result = engine.advance(book, stage="I01", confirmed=True)
    assert result["stage"] == "D01" and len(calls) == 1
    assert calls[0] == dict(
        book_id=book, permit=permit, release="confirmed", send=True, through="I01"
    )
    permit.proof = "2" * 64
    assert not engine.inspect_book(book)["released"]
    with pytest.raises(engine.EngineError):
        engine.release(book, confirmed=True)
    assert len(calls) == 1


@pytest.fixture
def named_unit(commission, monkeypatch):
    cfg, _, _ = commission
    submit = intake.submit
    output = cfg.workspace.parent / "studio" / "outputs" / "unit"

    def enroll(config, request_id, outline, attachments, out, **kwargs):
        return submit(config, "Studio_unit", outline, attachments, output, **kwargs)

    native = engine.story_serial.run
    observed = []

    def trace(config, meter, **options):
        response = native(config, meter, **options)
        with engine._registered(cfg, meter.ledger.db, options["book_id"]) as (db, meta, _):
            observed.append(engine._status(cfg, db, meta))
        return response

    monkeypatch.setattr(engine.story_serial, "run", trace)
    monkeypatch.setattr(intake, "submit", enroll)
    monkeypatch.setattr(engine.deployment, "config", lambda: cfg)
    return cfg, observed


def test_case_E12_studio_show_verified_prose_and_distinguish_candidates(named_unit, unit):
    tape, run, meter, book = unit
    cfg, history = named_unit
    assert [s["next_stage"] for s in history] == ["I02", "D06", "D09", "D10", "D12", "E12"]
    with engine._registered(cfg, meter.ledger.db, book) as (db, meta, pin):
        status = engine._status(cfg, db, meta)
        assert status["stage"] == "D12" and status["next_stage"] == "E12"
        result = engine._read(cfg, db)
        assert not result["chapters"] and not result["drafts"]
        assert any("P01" in m["title"] for m in result["materials"])
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", flow.DONE)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(flow.DONE)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    tape.expect("F04", "main", "passed")
    tape.expect("F05", "main", None)

    def lost(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise InterruptedError("lost_lock_ack")

    tape.runtime.clock.pause = lost
    with pytest.raises(InterruptedError, match="lost_lock_ack"):
        run("E12")
    tape.runtime.clock.pause = lambda _: None
    with engine._registered(cfg, meter.ledger.db, book) as (db, meta, _):
        pending = engine._status(cfg, db, meta)
        assert pending["terminal"] and not pending["published"] and pending["next_stage"] == "E12"
    assert run("E12")["stage"] == "E12" and not tape.queue
    assert tape.calls.count(("W04", "main")) == 1
    with engine._registered(cfg, meter.ledger.db, book) as (db, meta, pin):
        status = engine._status(cfg, db, meta)
        assert status["published"] and not status["next_stage"] and status["locked"] == 1
        result = engine._read(cfg, db)
        assert [ch["text"] for ch in result["chapters"]] == [flow.DONE]
        assert [ch["text"] for ch in result["drafts"]] == [flow.DONE]
        assert all("春雨" != m["text"] for m in result["materials"])
        json.dumps(result | status, ensure_ascii=False)


@pytest.mark.parametrize("unit", [2], indirect=True)
def test_case_E14_studio_advances_only_one_ordinary_chapter(named_unit, unit):
    _, history = named_unit
    tape, run, _, _ = unit
    assert history[-1]["next_stage"] == "E14" and history[-1]["next_chapter"] == 1
    first = "沈禾亲手递出账册，许川收到原账册。"
    event = action(first, "沈禾", "原账册", "交给", "已交付", "许川收到原账册")
    event["感知者"] = [dict(原称="沈禾", 所见所闻="许川收到原账册")]
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", first)
    tape.expect("V01", "main", flow.pickup.answer(flow.item(first), event))
    tape.expect("V02", "compare", None)
    assert run("E14", chapter=1)["locked"] == 1 and not tape.queue
    assert history[-1]["stage"] == "E14" and history[-1]["next_stage"] == "E12"
    assert history[-1]["next_chapter"] is None and not history[-1]["terminal"]


def test_case_T05_studio_denies_new_limit_and_preserves_unknown_holds(monkeypatch):
    with pytest.raises(engine.EngineError) as invalid:
        engine._check_window(SimpleNamespace(limit_fen=20001, report_fen=16000))
    assert invalid.value.code == "authorization_mismatch"
    with pytest.raises(engine.EngineError):
        engine._check_window(SimpleNamespace(limit_fen=20000, report_fen=17000))
    window = SimpleNamespace(limit_fen=20000, report_fen=16000)
    engine._check_window(window)
    notice = SimpleNamespace(
        totals=lambda ledger: dict(
            settled=160000000000,
            held=1500000000,
            unknown=500000000,
            remaining=38500000000,
            limit_fen=20000,
            report_fen=16000,
            warn=True,
            report_due=True,
            unit="nanoyuan",
            warning_id="never_expose",
        )
    )
    monkeypatch.setattr(engine.BudgetNotice, "current", lambda w: notice)
    data = engine._totals(SimpleNamespace(window=window), object())
    assert data["held"] == 1500000000 and data["unknown"] == 500000000
    assert data["remaining"] == 38500000000 and data["report_due"] and data["warn"]
    assert "warning_id" not in data


def test_case_D01_studio_workbench_binding_with_real_local_intake(local):
    from ops.studio.service import Service

    cfg, _ = local
    home = cfg.workspace.parent / "studio"
    svc = Service(cfg.workspace.parent, home)
    row = svc.run(
        dict(
            op="new",
            title="孤舟",
            form="独立故事单元",
            target=32000,
            view="第三人称限知",
            outline="冬日，宁安独自划船出海。\n\n北风裹着一只信封落在船头。",
        )
    )

    def step(row, op):
        return svc.dispatch(dict(op=op, id=row["id"], revision=row["revision"], confirmed=True))

    captured = step(row, "register")
    assert captured["registered"] and captured["snapshot"]["released"] is False
    assert step(captured, "release")["snapshot"]["released"]
    resumed = Service(cfg.workspace.parent, home).dispatch(dict(op="sync", id=row["id"]))
    assert resumed["snapshot"]["next_stage"] == "I01" and not resumed["chapters"]
    with pytest.raises(ValueError, match="受理"):
        svc.run(dict(op="spec", id=row["id"], revision=resumed["revision"]))
