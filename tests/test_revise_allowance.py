"""E05. Read actual T07 holds and charges at synthetic, replay-only rates."""

from contextlib import contextmanager
from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.gateway.approval import Approvals
from novel.gateway.budget import Accounting, Ledger, Limits, Policy, Price, Reservation
from novel.gateway.providers.response import Usage
from novel.prompts.routes import compatibility
from novel.storage.sqlite import Database
from novel.writing.release import Release
from tests.transport.test_dispatch import CURRENT
from tests.transport.test_dispatch import runtime_for_vectors as runtime_for_vectors

pytestmark = pytest.mark.offline


@contextmanager
def funded(release, tmp_path):
    runtime = release.service.runtime
    assert runtime.scope.space == "replay"
    caps = Limits(10, 120000, 100, 400000)
    policies = (
        Policy("q", "qwen", caps, caps, Price(100, 400, write=175)),
        Policy("d", "deepseek", caps, caps, Price(200, 400)),
        Policy("k", "kimi", caps, caps, Price(300, 700, 200, 450)),
    )
    with (
        Database(tmp_path / "allowance.db", subject=runtime.scope.subject) as db,
        pytest.MonkeyPatch.context() as patch,
    ):
        ledger = Ledger(db, runtime)
        for gateway in {release.gateway, release.writing}:
            assert gateway.accounting is None
            patch.setattr(gateway, "accounting", Accounting(ledger, policies, protected_fen=2))
        yield ledger


@pytest.fixture
def release(runtime_for_vectors):
    with compatibility():
        client = runtime_for_vectors[0]()[0]
        client.approval = Approvals(client.service)
        yield Release(client, None, {}, CURRENT)


def test_case_E05_flash_prices_all_rounds_on_one_account(runtime_for_vectors, tmp_path):
    from novel.verify.revise.allowance import check_budget

    # Reuse only the gateway from the signed T05 fixture, then price the active plan.
    with compatibility():
        client = runtime_for_vectors[0]()[0]
    client.approval = Approvals(client.service)
    current = Release(client, None, {}, CURRENT)
    with funded(current, tmp_path):
        meter = client.accounting
        client.accounting = replace(meter, policies=(meter.policies[1],))
        # 13 calls cost 149,209,600 at synthetic rates. Five closing calls add 64,000,000.
        assert check_budget(current, 15, closing=False) == 15
        assert check_budget(current, 22, closing=True) == 22
        with pytest.raises(MaterialError, match="budget_insufficient"):
            check_budget(current, 21, closing=True)


def test_case_E05_allowance_uses_max_input_price_output_and_real_pending_cost(release, tmp_path):
    from novel.verify.revise.allowance import check_budget

    with funded(release, tmp_path) as ledger:
        release.gateway.budget = 26
        # q16 twice + q8 + d16 thrice + d8 five times + k16 + k2 = 165,512,000.
        # Closing adds q16 and four d16 calls, giving 228,712,000. Round up once.
        assert check_budget(release, 17, closing=False) == 17
        assert check_budget(release, 23, closing=True) == 23
        with pytest.raises(MaterialError, match="budget_insufficient"):
            check_budget(release, 22, closing=True)
        p = release.gateway.accounting.policies[0]
        r = Reservation(release.book, "first", "a" * 64, 1, 20000, 20000, 26, 2)
        ledger.reserve(p, r)
        ledger.settle(r, Usage(20000, 20000, 40000, 0, 0, 20000, 0))
        assert check_budget(release, 1000, closing=True) == 23
        r = replace(r, logical="next", call_id="b" * 64, input_tokens=10000, max_output=10000)
        ledger.reserve(p, r)
        ledger.unknown(r)
        before = ledger.balance(release.book)
        assert before.held == 5_750_000 and before.settled == 10_000_000
        with pytest.raises(MaterialError, match="budget_insufficient"):
            check_budget(release, 1000, closing=True)
        assert check_budget(release, 1000, closing=False) == 17
        assert ledger.balance(release.book) == before


def test_case_E05_allowance_uses_writer_account_and_denies_uncertain_costs(
    release, tmp_path, runtime_for_vectors
):
    from novel.verify.revise.allowance import check_budget

    def check():
        return check_budget(release, 100, closing=True)

    with pytest.raises(MaterialError, match="budget_unknown"):
        check()
    release.writing = runtime_for_vectors[0]("W04")[0]
    with funded(release, tmp_path):
        for invalid in (None, True, -1):
            with pytest.raises(MaterialError):
                check_budget(release, invalid, closing=True)
        audit = release.gateway.accounting
        q, d, k = audit.policies
        release.gateway.accounting = replace(audit, policies=(q, d))
        writer = release.writing.accounting
        release.writing.accounting = replace(writer, policies=(k,))
        assert check() == 23
        release.writing.budget = 24
        with pytest.raises(MaterialError, match="budget_insufficient"):
            check()
        release.writing.budget = 100
        for policies in ((), (k, k), (replace(k, price=None),)):
            release.writing.accounting = replace(writer, policies=policies)
            with pytest.raises(MaterialError, match="budget_unknown"):
                check()
        release.writing.accounting = replace(
            writer, policies=(replace(k, price=Price(5000, 8000)),)
        )
        assert check() > 23


def test_case_E05_allowance_resolves_the_actual_multi_gateway_route(release, tmp_path):
    from novel.bootstrap.dispatch import Gateways
    from novel.core.rights import Receiver
    from novel.gateway.profiles.registry import Profile, Registry
    from novel.prompts import RoundKey, load_registry
    from novel.prompts.routes import alternate, primary
    from novel.verify.revise.allowance import check_budget
    from tests.transport.test_provider_integration import URLS

    # Pricing a proposed binding is not approval to dispatch it.
    with funded(release, tmp_path) as ledger:
        gateway = release.gateway
        gateway.registry = Registry(release.service)
        cards = "P07 P02.chapter L07.plan P08 W01 W04 V01 V02.independent V02.compare L07 V05.chapter W01.title"
        for name in cards.split():
            key = RoundKey(*name.split("."))
            route = alternate(key) if key.card == "W04" else primary(key)
            who = Receiver(key.card, route.provider, "cn", 0, False, False)
            purpose = "writer" if key.card in ("W04", "V05") else "review"
            release.profiles[key] = Profile(
                release.service.runtime.scope,
                release.book,
                key,
                route,
                who,
                URLS[route.provider],
                route.provider[0],
                purpose,
                load_registry().resolve(key, route=route).digest,
                "a" * 64,
                route.model,
            )
        release.gateway = release.writing = Gateways(
            (p, gateway) for p in release.profiles.values()
        )
        # Only W04 moves. Its maximum changes from 22,000,000 to 10,600,000.
        assert check_budget(release, 16, closing=False) == 16
        with pytest.raises(MaterialError, match="budget_unknown"):
            check_budget(release, 100, closing=True)
        assert ledger.balance(release.book).held == 0
