"""T07. Synthetic live identity inside the isolated SQLite fixture. No client or host ledger."""

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.gateway.budget import (
    DUAL_PROBE,
    BudgetError,
    DeepSeekWindow,
    Ledger,
    Limits,
    deepseek_policy,
)
from novel.gateway.budget.rates import FEN
from novel.gateway.providers.response import Usage
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH, PRO, flash_replay, primary
from tests.test_budget import api as api
from tests.test_budget import ledger as ledger
from tests.test_flash_budget import admit as legacy_admit
from tests.test_flash_budget import paid as paid
from tests.test_flash_budget import start_work, usage
from tests.test_lease import KEY

pytestmark = pytest.mark.offline


@pytest.fixture
def dual(paid):
    clock, old = paid
    grant = old.flash_window
    window = DeepSeekWindow(grant.start, grant.end, limit_fen=88, report_fen=10)
    caps = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(
        deepseek_policy(model, caps, caps, account="deepseek-live") for model in (FLASH, PRO)
    )
    return replace(old, policies=policies, flash_window=window)


def reserve(
    account,
    task,
    *,
    book=DUAL_PROBE,
    card=None,
    purpose="probe",
    attempt=1,
    inputs=12000,
    stream=None,
    book_fen=200,
    optional=False,
):
    key = RoundKey(card or ("W01" if task == 1 else "W04"))
    req = SimpleNamespace(book_id=book, task_id=task, request_id=f"case{task}", run_id="run")
    job = SimpleNamespace(request=req, attempt=attempt, step=1, purpose=purpose, optional=optional)
    wire = SimpleNamespace(
        key=key,
        route=primary(key),
        input_bound=inputs,
        stream=(key.card == "W04" if stream is None else stream),
    )
    fingerprint = sha256(f"{book}/{task}/{attempt}".encode()).hexdigest()
    packet = SimpleNamespace(wire=wire, frozen=SimpleNamespace(fingerprint=fingerprint))
    return account.admit(job, packet, book_fen, account.ledger.runtime)


def opened(account):
    return replace(account, flash_window=replace(account.flash_window, opened=True))


def test_case_T07_active_dual_limits_and_order(dual, paid):
    _, old = paid
    ledger = dual.ledger
    window = dual.flash_window
    for values in ({"limit_fen": 0}, {"report_fen": False}, {"report_fen": 89}):
        with pytest.raises(BudgetError, match="deepseek_limits"):
            replace(window, **values)
    for invalid in (None, old.flash_window):
        with pytest.raises(BudgetError, match="flash_tariff"):
            reserve(replace(dual, flash_window=invalid), 1)
    with pytest.raises(BudgetError):
        reserve(replace(dual, policies=old.policies), 1)
    with pytest.raises(BudgetError):
        reserve(replace(dual, policies=(replace(dual.policies[0], account="replay"),)), 1)
    with pytest.raises(BudgetError, match="flash_probe_required"):
        reserve(opened(dual), 1, book="too-early")
    for options in (
        dict(task=2),
        dict(task=1, card="W04"),
        dict(task=1, book="FlashProbe"),
        dict(task=1, purpose="writer"),
        dict(task=1, inputs=12001),
        dict(task=1, attempt=2),
        dict(task=1, stream=True),
    ):
        with pytest.raises(BudgetError, match="flash_probe"):
            reserve(dual, **options)
    assert ledger.flash_balance(window).probe_count == 0
    first = reserve(dual, 1)
    assert ledger.flash_balance(window).held == dual.policies[0].price.estimate(12000, 12288)
    assert ledger.settle(first, None) is None
    with pytest.raises(BudgetError, match="flash_probe"):
        reserve(dual, 2)
    assert ledger.settle(first, usage()) == 400400
    with pytest.raises(BudgetError, match="flash_probe"):
        reserve(dual, 2, stream=False)
    second = reserve(dual, 2)
    assert ledger.flash_balance(window).held == dual.policies[1].price.estimate(12000, 16384)
    assert ledger.settle(second, usage()) == 1_443_000
    with pytest.raises(BudgetError, match="flash_probe_required"):
        reserve(dual, 1, book="still-closed")
    assert reserve(opened(dual), 1, book="ready")


def test_case_T07_active_dual_old_holds_warn_restart_and_late_settlement(dual, paid):
    clock, old = paid
    with flash_replay():
        legacy = start_work(old)
        pending = legacy_admit(legacy, 1, book_id="previous")
        legacy.ledger.unknown(pending)
    w = dual.flash_window
    ledger = dual.ledger
    before = ledger.flash_balance(w)
    assert before.settled == 800800 and before.held == before.unknown == 152_000_000
    assert not before.probe_count and not before.warn
    with pytest.raises(BudgetError, match="flash_window"):
        ledger.flash_balance(
            replace(w, start=w.start + timedelta(days=1), end=w.end + timedelta(days=1))
        )

    ledger.settle(reserve(dual, 1), usage())
    request = reserve(dual, 2)
    assert not ledger.flash_balance(w).warn
    bill = Usage(12000, 16384, 28384, 0, None, 12000, 0)
    assert ledger.settle(request, bill) == ledger.settle(request, bill) == 275_184_000
    state = ledger.flash_balance(w)
    assert state.warn and state.probe_count == state.probe_settled == 2
    assert state.settled == before.settled + state.probe_cost and state.held == before.held
    assert state.remaining == w.limit_fen * FEN - state.held - state.settled
    clock.seconds += 86400
    fresh = replace(opened(dual), ledger=Ledger(ledger.db, ledger.runtime))
    assert fresh.ledger.flash_balance(w) == state
    with pytest.raises(BudgetError, match="flash_budget_exhausted"):
        reserve(fresh, 2, book="second")
    with pytest.raises(BudgetError, match="budget_exhausted"):
        reserve(fresh, 1, book="limited", book_fen=10)
    with pytest.raises(BudgetError, match="protected"):
        reserve(replace(fresh, protected_fen=40), 1, book="extra", optional=True)
    assert fresh.ledger.settle(pending, usage(), period="off_peak") == 400400
    assert not fresh.ledger.flash_balance(w).held
    pro = reserve(fresh, 2, book="second")
    fresh.ledger.unknown(pro)
    with pytest.raises(BudgetError, match="flash_budget_exhausted"):
        reserve(fresh, 1, book="third")
    clock.seconds = 30 * 86400
    with pytest.raises(BudgetError, match="flash_expired"):
        reserve(fresh, 1, book="later")


def test_case_T07_active_dual_no_probe_retry(dual):
    first = reserve(dual, 1)
    assert dual.ledger.reject(first, "temporary", KEY) is None
    with pytest.raises(BudgetError):
        reserve(dual, 1, attempt=2)
    with pytest.raises(BudgetError, match="flash_probe"):
        reserve(dual, 2)
    state = dual.ledger.flash_balance(dual.flash_window)
    assert state.probe_count == 1 and state.probe_settled == state.held == state.settled == 0
