"""T07. Local bounds, accounting and recovery for DeepSeek Flash, no client."""

import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest

from novel.gateway.providers.response import parse_response
from novel.prompts import RoundKey, Route
from novel.prompts.routes import flash_replay
from novel.storage.sqlite import Database
from tests.test_budget import api as api
from tests.test_budget import book
from tests.test_budget import ledger as ledger

pytestmark = pytest.mark.offline
DAY = date(2026, 12, 15)  # Tue 08:00 in the existing clock fixture
ROUTE = Route("deepseek", "deepseek-flash", "high", 16000, 40000, "text")


def policy(api, holiday=False):
    caps = api.Limits(4, 56000, 12, 100000)
    return api.flash_policy(caps, caps, holidays=None if holiday is None else {DAY: holiday})


def usage():
    frame = {
        "id": "flash-synthetic",
        "model": ROUTE.model,
        "choices": [{"index": 0, "message": {"content": "回放"}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 80,
            "total_tokens": 180,
            "prompt_tokens_details": {"cached_tokens": 20},
            "prompt_cache_hit_tokens": 20,
            "prompt_cache_miss_tokens": 80,
            "completion_tokens_details": {"reasoning_tokens": 60},
        },
    }
    result = parse_response(ROUTE, (json.dumps(frame).encode(),), stream=False, elapsed_ns=1)
    assert result.status == "ok"
    return result.usage


def test_case_T07_flash_probe_reserves_peak_without_discounts(api, ledger):
    _, meter = ledger
    assert api.flash_estimate(12000, 16000, copies=2) == (152000000, 304000000)
    assert api.flash_estimate(100, 80, cached=20) == (400400, 800800)
    with pytest.raises(api.BudgetError):
        api.flash_estimate(100, 80, cached=101)
    p = policy(api)
    first = book(api, input_tokens=12000, max_output=16000, budget_fen=30)
    meter.reserve(p, first)
    meter.unknown(first)
    second = replace(first, logical="structured", call_id="b" * 64)
    with pytest.raises(api.BudgetError, match="budget_exhausted"):
        meter.reserve(p, second)
    meter.reserve(p, replace(second, budget_fen=31))
    assert meter.balance("A") == api.Balance(304000000, 0)


@pytest.mark.parametrize(
    ("at", "holiday", "amount"),
    [
        (3600, False, 800800),
        (4 * 3600, None, 400400),
        (6 * 3600, False, 800800),
        (10 * 3600, None, 400400),
        (3600, True, 400400),
        (4 * 86400 + 3600, None, 400400),
    ],
)
def test_case_T07_flash_actual_local_period_cache_alias_and_reasoning(
    api, ledger, at, holiday, amount
):
    clock, meter = ledger
    clock.seconds = at
    req = book(api)
    meter.reserve(policy(api, holiday), req)
    assert meter.balance("A").held == 4400000
    assert meter.settle(req, usage()) == amount
    assert meter.settle(req, usage()) == amount
    assert meter.balance("A") == api.Balance(0, amount)


@pytest.mark.parametrize(
    ("at", "finish", "holiday"),
    [
        (3599, 3600, False),
        (3599, 3600, None),
        (3600, 3600, None),
        (3600, 6 * 3600, False),
        (3600, 3300, False),
    ],
)
def test_case_T07_flash_uncertain_period_keeps_usage_until_reconciled(
    api, ledger, at, finish, holiday
):
    clock, meter = ledger
    clock.seconds = at
    req = book(api)
    meter.reserve(policy(api, holiday), req)
    clock.seconds = finish
    assert meter.settle(req, usage()) is None
    reopened = api.Ledger(meter.db, meter.runtime)
    assert reopened.balance("A") == api.Balance(4400000, 0)
    with pytest.raises(api.BudgetError, match="conflicting_usage"):
        reopened.settle(req, replace(usage(), cached_tokens=30, uncached_tokens=70), period="peak")
    with pytest.raises(api.BudgetError):
        reopened.reject(req, "not_sent", None)
    assert reopened.settle(req, usage(), period="peak") == 800800
    with pytest.raises(api.BudgetError):
        reopened.settle(req, usage(), period="off_peak")


@pytest.mark.parametrize("field", ["cached_tokens", "uncached_tokens"])
def test_case_T07_flash_missing_input_split_is_not_free_or_estimated(api, ledger, field):
    clock, meter = ledger
    req = book(api)
    meter.reserve(policy(api), req)
    assert meter.settle(req, None) is None
    assert meter.settle(req, replace(usage(), **{field: None})) is None
    assert meter.balance("A") == api.Balance(4400000, 0)
    clock.seconds = 3601
    assert meter.settle(req, usage()) == 400400
    # A restored T05 journal may still carry the partial response after reconciliation.
    assert meter.settle(req, replace(usage(), **{field: None})) == 400400
    assert meter.balance("A") == api.Balance(0, 400400)


def test_case_T07_flash_static_replay_price_cannot_authorize_paid_route(api, ledger):
    _, meter = ledger
    request = SimpleNamespace(book_id="A", task_id=1, request_id="one", run_id="run")
    job = SimpleNamespace(request=request, optional=False, attempt=1, step=1)
    wire = SimpleNamespace(key=RoundKey("W04"), route=ROUTE, input_bound=12000)
    packet = SimpleNamespace(wire=wire, frozen=SimpleNamespace(fingerprint="a" * 64))
    p = policy(api)
    fake = api.Policy(p.account, p.provider, p.service, p.local, api.Price(1, 1))
    live = replace(meter.runtime, scope=replace(meter.runtime.scope, space="live"))
    guarded = api.Accounting(api.Ledger(meter.db, live), (fake,))
    with pytest.raises(api.BudgetError, match="flash_tariff"):
        guarded.admit(job, packet, 100, live)
    api.Accounting(meter, (fake,)).admit(job, packet, 100, meter.runtime)
    assert meter.balance("A").held == 28000


@pytest.fixture
def paid(api, ledger):
    from datetime import timedelta

    clock, old = ledger
    live = replace(old.runtime, scope=replace(old.runtime.scope, space="live"))
    meter = api.Ledger(old.db, live)
    start = clock.utc_now()
    caps = api.Limits(500, 10**8, 1000, 10**9)
    return clock, api.Accounting(
        meter,
        (api.flash_policy(caps, caps),),
        flash_window=api.FlashWindow(start, start + timedelta(days=30)),
    )


def admit(
    m,
    task,
    *,
    book_id="FlashProbe",
    card=None,
    attempt=1,
    inputs=12000,
    outputs=16000,
    purpose="probe",
    label="",
    optional=False,
    supersede=False,
):
    from hashlib import sha256

    req = SimpleNamespace(book_id=book_id, task_id=task, request_id=f"call{task}", run_id="run")
    job = SimpleNamespace(request=req, optional=optional, attempt=attempt, step=1, purpose=purpose)
    route = replace(ROUTE, max_output=outputs)
    wire = SimpleNamespace(
        key=RoundKey(card or ("W04" if task == 1 else "P07")), route=route, input_bound=inputs
    )
    call = sha256(f"{book_id}-{task}-{attempt}-{label}".encode()).hexdigest()
    packet = SimpleNamespace(wire=wire, frozen=SimpleNamespace(fingerprint=call))
    return m.admit(job, packet, 7000, m.ledger.runtime, supersede=supersede)


def start_work(m):
    for i in (1, 2):
        req = admit(m, i)
        assert m.ledger.settle(req, usage()) == 400400
    return replace(m, flash_window=replace(m.flash_window, opened=True))


def test_case_T07_flash_live_probes_order_closed_until_two_settled_and_released(api, paid):
    _, m = paid
    meter = m.ledger
    with pytest.raises(api.BudgetError):
        admit(replace(m, flash_window=None), 1)
    with pytest.raises(api.BudgetError):
        admit(replace(m, policies=(replace(m.policies[0], account="other"),)), 1)
    opened = replace(m, flash_window=replace(m.flash_window, opened=True))
    with pytest.raises(api.BudgetError):
        admit(opened, 1, book_id="early")
    for wrong in (
        dict(task=2),
        dict(task=1, card="P07"),
        dict(task=1, purpose="writer"),
        dict(task=1, attempt=2),
        dict(task=1, inputs=12001),
        dict(task=1, outputs=16001),
    ):
        with pytest.raises(api.BudgetError):
            admit(m, **wrong)
    first = admit(m, 1)
    meter.unknown(first)
    with pytest.raises(api.BudgetError):
        admit(m, 2)
    meter.settle(first, usage())
    with pytest.raises(api.BudgetError):
        admit(m, 1, label="new-envelope")
    second = admit(m, 2)
    meter.settle(second, usage())
    balance = meter.flash_balance(m.flash_window)
    assert (balance.probe_count, balance.probe_settled, balance.probe_cost) == (2, 2, 800800)
    for bad in (dict(task=3), dict(task=2, attempt=2), dict(task=1, book_id="normal")):
        with pytest.raises(api.BudgetError):
            admit(m, **bad)
    assert admit(opened, 1, book_id="normal")


def test_case_T07_flash_refused_probe_no_retry_even_with_new_logical_id(api, paid):
    clock, m = paid
    from tests.test_lease import KEY

    first = admit(m, 1)
    assert m.ledger.reject(first, "rate_limited", KEY, retry_after=3) is None
    clock.seconds = 600
    for task, attempt in ((1, 2), (1, 1), (2, 1)):
        with pytest.raises(api.BudgetError):
            admit(m, task, attempt=attempt, label="different")
    state = m.ledger.flash_balance(m.flash_window)
    assert state.probe_count == 1 and state.probe_settled == state.held == state.settled == 0


def test_case_T07_flash_aggregate_nested_cap_restart_expiry_and_race(api, paid):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    from novel.gateway.providers.response import Usage

    clock, m = paid
    m = start_work(m)
    for i in range(60):
        req = admit(m, i + 1, book_id="first", inputs=1, outputs=250000)
        m.ledger.settle(req, Usage(1, 250000, 250001, 0, None, 1, None))
        assert m.ledger.flash_balance(m.flash_window).warn == (i == 59)
    clock.seconds = 86400
    reopened = replace(m, ledger=api.Ledger(m.ledger.db, m.ledger.runtime))
    state = reopened.ledger.flash_balance(m.flash_window)
    assert state.settled == 60000860800 and state.remaining == 9999139200
    for i in (1, 2):
        m.ledger.unknown(admit(m, i, book_id="locked", inputs=1, outputs=375000))

    # A second book and a restarted task compete for the last 3 yuan hold.
    # Worker threads do not inherit the archived fixture's context variable.
    @flash_replay()
    def compete(caller, title):
        try:
            return admit(caller, 1, book_id=title, inputs=1, outputs=375000)
        except api.BudgetError as exc:
            assert str(exc) == "flash_budget_exhausted"
            return None

    with Database(m.ledger.db.path, subject=m.ledger.runtime.scope.subject) as other:
        concurrent = replace(m, ledger=api.Ledger(other, m.ledger.runtime))
        with ThreadPoolExecutor(2) as pool:
            won = [
                r
                for r in pool.map(compete, (reopened, concurrent), ("second", "third"))
                if r is not None
            ]
    assert len(won) == 1
    m.ledger.unknown(won[0])
    clock.seconds = 7 * 86400
    assert compete(reopened, "fourth") is None
    state = m.ledger.flash_balance(m.flash_window)
    assert state.held == 9000006000 and state.remaining == 999133200 and state.warn
    with pytest.raises(api.BudgetError, match="protected"):
        admit(replace(m, protected_fen=90), 1, book_id="optional", optional=True)
    w = m.flash_window
    with pytest.raises(api.BudgetError):
        shifted = replace(w, start=w.start + timedelta(days=1), end=w.end + timedelta(days=1))
        admit(replace(m, flash_window=shifted), 1, book_id="new")
    clock.seconds = 30 * 86400
    with pytest.raises(api.BudgetError):
        admit(m, 1, book_id="expired")
    assert state == m.ledger.flash_balance(w)


def test_case_T07_flash_unknown_and_approved_retry_count_separately(api, paid):
    clock, m = paid
    m = replace(start_work(m), replace_unknown=True)
    first = admit(m, 3, book_id="novel")
    m.ledger.unknown(first)
    after_lost = m.ledger.flash_balance(m.flash_window)
    assert after_lost.held == 152000000
    clock.seconds = 610
    with pytest.raises(api.BudgetError, match="reconcile_required"):
        admit(m, 3, book_id="novel", attempt=2)
    second = admit(m, 3, book_id="novel", attempt=2, supersede=True)
    assert m.ledger.flash_balance(m.flash_window).held == 304000000
    m.ledger.settle(second, usage())
    m.ledger.settle(first, usage())
    state = m.ledger.flash_balance(m.flash_window)
    assert state.held == 0 and state.settled == 4 * 400400 and state.probe_cost == 2 * 400400


def test_case_T07_warning_before_next_call_shared_across_books(api, paid, tmp_path, capsys):
    from novel.bootstrap.flash_session import BudgetNotice
    from novel.gateway.providers.response import Usage

    clock, m = paid
    notice = BudgetNotice(tmp_path, m.flash_window)
    m = start_work(replace(m, ledger=api.Ledger(m.ledger.db, m.ledger.runtime, on_charge=notice)))
    # 59 settled yuan plus a hold above one yuan is not enough to alert.
    for i in range(59):
        m.ledger.settle(
            admit(m, i + 1, book_id="first", inputs=1, outputs=250000),
            Usage(1, 250000, 250001, 0, None, 1, None),
        )
    pending = admit(m, 1, book_id="other", inputs=1, outputs=250000)
    m.ledger.unknown(pending)
    assert capsys.readouterr().err == ""
    final = admit(m, 60, book_id="first", inputs=1, outputs=250000)
    bill = Usage(1, 250000, 250001, 0, None, 1, None)
    m.ledger.settle(final, bill)
    event = json.loads(capsys.readouterr().err)
    assert event["event"] == "flash_budget_warning" and event["unit"] == "nanoyuan"
    assert event["settled"] == 60000860800 and event["held"] == event["unknown"] == 2000002000
    assert event["remaining"] == 7999137200
    assert "first" not in str(event) and "other" not in str(event)
    assert notice.totals(m.ledger)["report_due"]
    notice.acknowledge(m.ledger, event["warning_id"])
    m.ledger.settle(final, bill)
    clock.seconds = 86400
    with Database(m.ledger.db.path, subject=m.ledger.runtime.scope.subject) as db:
        again = BudgetNotice(tmp_path, m.flash_window)
        reopened = api.Ledger(db, m.ledger.runtime, on_charge=again)
        again(reopened)
        reopened.settle(pending, bill)
        assert not again.totals(reopened)["report_due"]
    assert capsys.readouterr().err == ""


def test_case_T07_warning_retry_after_broken_output_has_no_new_charge(
    api, paid, tmp_path, monkeypatch, capsys
):
    from novel.bootstrap.flash_session import BudgetNotice
    from novel.gateway.providers.response import Usage

    _, m = paid
    m = start_work(m)
    notice = BudgetNotice(tmp_path, m.flash_window)
    m = replace(m, ledger=api.Ledger(m.ledger.db, m.ledger.runtime, on_charge=notice))

    def unavailable(*args, **kwargs):
        raise BrokenPipeError

    with monkeypatch.context() as patch:
        patch.setattr("novel.bootstrap.flash_session.print", unavailable, raising=False)
        for i in range(60):
            req = admit(m, i + 1, book_id="first", inputs=1, outputs=250000)
            m.ledger.settle(req, Usage(1, 250000, 250001, 0, None, 1, None))
        assert notice.totals(m.ledger)["report_due"]
        with pytest.raises(api.BudgetError, match="flash_warning_output"):
            admit(m, 61, book_id="first")
    state = m.ledger.flash_balance(m.flash_window)
    assert state.settled == 60000860800 and state.held == 0
    recovered = BudgetNotice(tmp_path, m.flash_window)
    m = replace(m, ledger=api.Ledger(m.ledger.db, m.ledger.runtime, on_charge=recovered))
    assert m.ledger.flash_balance(m.flash_window) == state
    assert recovered.totals(m.ledger)["report_due"]
    assert capsys.readouterr().err == ""  # Read-only access does not consume the notice.
    assert admit(m, 61, book_id="first")
    assert json.loads(capsys.readouterr().err)["settled"] == state.settled
    assert m.ledger.flash_balance(m.flash_window).settled == state.settled
    assert recovered.totals(m.ledger)["report_due"]


def test_case_T07_flash_session_report_survives_interruption_and_cli_ack(
    paid, tmp_path, monkeypatch, capsys
):
    """Use the session and CLI with an isolated catalog and no transport or credentials."""
    from novel.bootstrap import flash_session as fs
    from novel.gateway.providers.response import Usage
    from ops import flash

    _, base = paid
    m = start_work(base)
    runtime = m.ledger.runtime
    cfg = SimpleNamespace(
        catalog_db=m.ledger.db.path, subject=runtime.scope.subject, book_dir=lambda _: tmp_path
    )
    with Database(tmp_path / "book.sqlite3", subject=cfg.subject, book_id="FlashProbe"):
        pass
    (tmp_path / ".local/flash").mkdir(parents=True)
    permit = fs.Permit(cfg, base.flash_window, "synthetic")
    monkeypatch.setattr(fs, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(fs, "config", lambda: cfg)
    monkeypatch.setattr(fs.Permit, "read", lambda _: permit)
    monkeypatch.setattr(fs, "build_runtime", lambda _: runtime)
    monkeypatch.setattr(fs, "initial", lambda *_: m.flash_window)
    monkeypatch.setattr(fs, "tariff", lambda: m.policies[0])
    monkeypatch.setattr(flash, "run", lambda *_: pytest.fail("ack must not run a probe"))
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    notice = fs.BudgetNotice.current(m.flash_window)
    with pytest.raises(PermissionError, match="flash_warning"):
        notice.acknowledge(m.ledger, notice.warning_id)
    bill = Usage(1, 250000, 250001, 0, None, 1, None)
    with pytest.raises(InterruptedError), fs.session() as (_, active):
        for i in range(60):
            req = admit(active, i + 1, book_id="batch", inputs=1, outputs=250000)
            active.ledger.settle(req, bill)
        # Read a flushed event while the batch is still running, then lose the consumer.
        event = json.loads(capsys.readouterr().err)
        assert event["warning_id"] == notice.warning_id and event["settled"] == 60000860800
        active.ledger.settle(admit(active, 61, book_id="batch"), usage())
        raise InterruptedError
    interrupted = capsys.readouterr()
    assert not interrupted.err and json.loads(interrupted.out)["report_due"]
    with fs.session():
        pass
    resumed = capsys.readouterr()
    status = json.loads(resumed.out)
    assert not resumed.err and status["warn"] and status["report_due"]
    assert status["warning_id"] == event["warning_id"]
    assert status["settled"] == event["settled"] + 400400
    with fs.session() as (_, active):
        active.ledger.settle(admit(active, 62, book_id="batch"), usage())
        pending = json.loads(capsys.readouterr().err)
        assert pending["warning_id"] == event["warning_id"]
    assert json.loads(capsys.readouterr().out)["report_due"]
    basis = m.ledger.flash_balance(m.flash_window)
    # Only the operator who actually relayed the report acknowledges it.
    with pytest.raises(PermissionError, match="flash_warning"):
        notice.acknowledge(m.ledger, "wrong-grant")
    assert notice.totals(m.ledger)["report_due"]
    monkeypatch.setattr("sys.argv", ["ops.flash", "--ack-budget-report", event["warning_id"]])
    for _ in range(2):
        assert flash.main() == 0
        ack = json.loads(capsys.readouterr().out)
        assert ack["warn"] and not ack["report_due"]
    assert m.ledger.flash_balance(m.flash_window) == basis
    with fs.session() as (_, active):
        active.ledger.settle(admit(active, 63, book_id="batch"), usage())
    completed = capsys.readouterr()
    assert not completed.err and not json.loads(completed.out)["report_due"]
