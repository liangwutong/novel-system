"""T07. One isolated catalog, separate book ceilings and native dual-model packets."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from novel.gateway.budget import Balance, BudgetError, Ledger
from novel.gateway.budget.rates import FEN
from novel.gateway.dispatch import DispatchError, Gateway
from novel.prompts.routes import PRO
from tests.test_active_examples import registered
from tests.test_active_limits import accounting, sample
from tests.test_budget import api as api
from tests.test_budget import book as reservation
from tests.test_budget import ledger as ledger
from tests.test_gemini_wire import TEMPLATE
from tests.transport.test_active_dispatch import book as book
from tests.transport.test_active_dispatch import tape

pytestmark = pytest.mark.offline


def test_case_T07_active_interrupted_writer_blocks_other_book(
    tmp_path, monkeypatch, active_evidence
):
    # The two outputs alone cost over 54 fen at peak. Each request fits separately.
    config = TEMPLATE.with_name("deepseek.example.toml").read_text()
    (tmp_path / "deepseek.toml").write_text(config.replace("budget_fen = 0", "budget_fen = 53"))
    with registered(tmp_path, monkeypatch, "A", plan="deepseek") as (story, _, _, sent):
        runtime = story.gateway.service.runtime
        writer = story.profiles["W04"]
        probe, _ = story._probes[writer.mode]
        gateway = story.gateway._routes[probe]
        original = gateway.prepare
        replays = []

        def interrupted(job):
            packet = original(job)
            active_evidence(packet.compiled, packet.wire)
            replay = tape(runtime, packet, "W04", True)
            replays.append(replay)
            monkeypatch.setattr(gateway, "_transport", replay)
            return packet

        monkeypatch.setattr(gateway, "prepare", interrupted)
        with pytest.raises(DispatchError, match="interrupted"):
            story.probe("W04", send=True)
        replays[-1].finish()
        assert not sent
        pending = gateway.accounting.ledger.balance(writer.book_id)
        assert pending.held > 44 * FEN and not pending.settled
        assert all(r.operation != "dispatch" for r in story.gateway.service.recover().receipts)

    with registered(tmp_path, monkeypatch, "B", plan="deepseek") as (story, _, _, sent):
        reviewer = story.profiles["W01"]
        meter, ceiling = story.gateway.billing(reviewer.key, reviewer)
        assert reviewer.book_id != writer.book_id and ceiling == 53
        assert meter.ledger.balance(writer.book_id) == pending
        # A new service day changes rate quotas, never the outstanding project holds.
        meter.ledger.runtime.clock.seconds += 86400
        with pytest.raises(BudgetError, match="project_budget_exhausted"):
            story.probe("W01", send=True)
        assert not sent and meter.ledger.balance(reviewer.book_id) == Balance(0, 0)
        assert meter.ledger.balance(writer.book_id) == pending


def test_case_T07_active_book_and_project_limits_bound_separately(book):
    prepare, service, _, _ = book
    client, job, _, _, replay = prepare()
    service.db.write(
        lambda c: (
            c.execute(
                "INSERT INTO submissions(book_id,request_id,input_sha256,manifest,budget_fen,task_id) VALUES(?,?,?,?,?,?)",
                ("甲", "提交", "d" * 64, b"{}", 10, 1),
            ).rowcount
        )
    )

    def freeze(cap):
        client_for_book = Gateway(client.config, service, client.authority, replay, cap)
        return client_for_book.prepare(job).frozen

    a, b = freeze(20), freeze(30)
    assert a.fingerprint != b.fingerprint
    for cap, packet in ((20, a), (30, b)):
        context = json.loads(packet.data)["context"]
        assert context["budget"] == 10 and context["project_fen"] == cap
    assert not replay.receipts()


def test_case_T07_active_settled_cost_and_protected_reserve_across_models(api, ledger):
    clock, meter = ledger
    flash, pro = accounting(api, meter).policies
    first = reservation(api, input_tokens=1000, max_output=1000, budget_fen=5)
    meter.reserve(pro, first, project_fen=5)
    # Exact 1.8 fen off-peak. Preserve both the original charge and the lower book ceiling.
    usage = replace(
        sample(PRO).usage,
        prompt_tokens=1000,
        completion_tokens=1000,
        total_tokens=2000,
        cached_tokens=0,
        uncached_tokens=1000,
    )
    assert meter.settle(first, usage) == 18_000_000
    clock.seconds += 86400
    reopened = Ledger(meter.db, meter.runtime)
    second = replace(
        first,
        book="B",
        call_id="b" * 64,
        max_output=2500,
        optional=True,
        budget_fen=4,
        protected_fen=1,
    )
    # 2.2 fen fits book B, but the shared remainder after it would be zero at 4 fen.
    with pytest.raises(BudgetError, match="protected"):
        reopened.reserve(flash, second, project_fen=4)
    with pytest.raises(BudgetError, match="^budget_exhausted$"):
        reopened.reserve(flash, replace(second, budget_fen=2), project_fen=5)
    reopened.reserve(flash, second, project_fen=5)
    assert reopened.balance("A") == Balance(0, 18_000_000)
    assert reopened.balance("B") == Balance(22_000_000, 0)


def test_case_T07_active_project_admission_atomic_across_accounts(api, ledger):
    _, meter = ledger
    flash, pro = accounting(api, meter).policies
    first = reservation(api, budget_fen=2)
    second = replace(first, book="B", call_id="b" * 64, max_output=1100)

    # Account quotas are independent; 1.62 + 1.00 fen cannot both enter a 2-fen project.
    def submit(policy, req):
        try:
            meter.reserve(policy, req, project_fen=2)
            return True
        except BudgetError as exc:
            assert str(exc) == "project_budget_exhausted"
            return False

    with ThreadPoolExecutor(2) as pool:
        results = pool.map(submit, (pro, replace(flash, account="second")), (first, second))
        assert sum(results) == 1
    assert meter.balance("A").held + meter.balance("B").held in (16_200_000, 10_000_000)
