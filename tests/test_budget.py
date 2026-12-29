"""T07. Actual SQL windows and money holds, only synthetic rates and transport."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from novel.gateway.providers.response import Usage
from novel.storage.sqlite import Database
from tests.test_lease import KEY, Clock
from tests.transport.test_dispatch import consume, valid
from tests.transport.test_dispatch import run as run

pytestmark = pytest.mark.offline


@pytest.fixture
def api():
    from novel.gateway import budget

    return budget


@pytest.fixture
def ledger(tmp_path, api):
    clock = Clock()
    runtime = clock.runtime()
    with Database(tmp_path / "catalog.db", subject=runtime.scope.subject) as db:
        yield clock, api.Ledger(db, runtime)


def limit(api, **limits):
    caps = api.Limits(
        **({"rpm": 12, "tpm": 10000, "requests_day": 90, "tokens_day": 120000} | limits)
    )
    return api.Policy("test-account", "kimi", caps, caps, api.Price(13000, 68000, 1300, 13000))


def book(api, **changes):
    return replace(api.Reservation("A", "logical", "a" * 64, 1, 600, 400, 10, 1), **changes)


def usage():
    return Usage(100, 80, 180, 20, 30, 50, 60)


def test_case_T07_units_cache_alias_and_unknown_are_not_double_charged(api, ledger):
    clock, meter = ledger
    policy = limit(api)
    req = book(api)
    meter.reserve(policy, req)
    assert meter.balance("A").held == 600 * 13000 + 400 * 68000
    meter.unknown(req)
    assert meter.balance("A").held > 0 and meter.balance("A").settled == 0
    assert meter.settle(req, None) is None
    assert meter.settle(req, replace(usage(), cached_tokens=None)) is None
    expected = 20 * 1300 + 80 * 13000 + 80 * 68000
    assert meter.settle(req, usage()) == expected
    assert meter.settle(req, usage()) == expected
    assert meter.balance("A") == api.Balance(0, expected)
    with pytest.raises(api.BudgetError):
        meter.settle(req, Usage(120, 90, 210, 20, 30, 70, 40))
    with pytest.raises(api.BudgetError):
        meter.reserve(policy, req)


def test_case_T07_rolling_shared_across_books_and_single_active_request(api, ledger):
    clock, meter = ledger
    p = replace(limit(api), local=api.Limits(1, 5000, 10, 6000))
    a, b = book(api), book(api, book="B", call_id="b" * 64)

    def claim(req):
        try:
            meter.reserve(p, req)
            return req
        except api.Wait:
            return None

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(claim, (a, b))
    assert bool(first) != bool(second)
    winner = first or second
    other = b if winner == a else a
    meter.settle(winner, usage())
    clock.seconds = 59
    with pytest.raises(api.Wait) as wait:
        meter.reserve(p, other)
    assert wait.value.seconds == 1
    clock.seconds = 60
    meter.reserve(p, other)


def test_case_T07_daily_reset_local_midnight_actual_or_reserved_quota(api, ledger):
    clock, meter = ledger
    p = limit(api, tokens_day=1200)
    a, b = book(api), book(api, logical="next", call_id="b" * 64)
    clock.seconds = 16 * 3600 - 80
    meter.reserve(p, a)
    meter.settle(a, usage())
    clock.seconds += 61
    with pytest.raises(api.Wait) as wait:
        meter.reserve(p, b)
    assert wait.value.seconds == 19
    clock.seconds += 19
    meter.reserve(p, b)
    meter.settle(b, usage())
    # The alternative quota policy calibrates the same whole-account limit with actual tokens.
    clock.seconds += 61
    meter.reserve(replace(p, reserved_tokens=False), replace(a, logical="third", call_id="c" * 64))


def test_case_T07_optional_cannot_spend_required_reserve_even_after_restart(api, ledger):
    clock, meter = ledger
    policy = limit(api)
    a = book(api, budget_fen=8, protected_fen=2)
    meter.reserve(policy, a)
    meter.unknown(a)
    b = replace(a, logical="second", call_id="b" * 64, optional=True)
    second = api.Ledger(meter.db, meter.runtime)
    with pytest.raises(api.BudgetError, match="protected"):
        second.reserve(policy, b)
    second.reserve(policy, replace(b, optional=False))
    assert second.balance("A").held == 2 * (600 * 13000 + 400 * 68000)
    assert second.balance("B") == api.Balance(0, 0)


def test_case_T07_retry_after_auth_and_repeated_unknown(api, ledger):
    clock, meter = ledger
    p = limit(api)
    req = book(api)
    for turn in range(1, 5):
        meter.reserve(p, req)
        delay = meter.reject(req, "rate_limited", KEY, retry_after=5)
        next_req = replace(req, attempt=turn + 1, call_id=str(turn) * 64)
        if turn == 4:
            assert delay is None
            with pytest.raises(api.BudgetError, match="retry_limit"):
                meter.reserve(p, next_req)
        else:
            assert delay == max(5, 2 ** (turn - 1))
            with pytest.raises(api.Wait) as wait:
                meter.reserve(p, next_req)
            assert wait.value.seconds == delay
            clock.seconds += delay
            req = next_req
    auth = book(api, logical="auth", call_id="d" * 64)
    # The last 429 still imposes the account wait after logical retries are exhausted.
    with pytest.raises(api.Wait, match="rate_limited"):
        meter.reserve(p, auth)
    clock.seconds += 5
    meter.reserve(p, auth)
    assert meter.reject(auth, "authentication", KEY) is None
    with pytest.raises(api.BudgetError, match="authentication"):
        meter.reserve(p, replace(auth, attempt=2, call_id="e" * 64))
    assert meter.balance("A") == api.Balance(0, 0)


def test_case_T07_real_gateway_holds_before_transport_and_settles_once(api, run, tmp_path):
    prepare, clock, service, _ = run
    client, job, lease, replay, event = prepare()
    with Database(tmp_path / "catalog.db", subject=service.runtime.scope.subject) as db:
        meter = api.Ledger(db, service.runtime)
        caps = api.Limits(10, 48000, 100, 200000)
        policy = api.Policy("test-account", "qwen", caps, caps, api.Price(10000, 30000))
        client.accounting = api.Accounting(meter, (policy,))
        sent = []
        from novel.core.runtime import Phase

        def witness(e):
            if e.phase == Phase.AFTER_SEND:
                sent.append(meter.balance("甲").held)

        clock.pause = witness

        def send():
            return client.dispatch(job, lease, expected=event["sha256"], check=valid, write=consume)

        old = send()
        assert send() == old and len(sent) == 1 and sent[0] > 0
        replay.finish()
        assert meter.balance("甲") == api.Balance(0, 301 * 10000 + 61 * 30000)
        assert service.latest(1).reservation == event["sha256"]


@pytest.fixture
def connected(api, run, tmp_path):
    prepare, clock, service, _ = run
    client, job, lease, replay, event = prepare()
    with Database(tmp_path / "catalog.db", subject=service.runtime.scope.subject) as db:
        meter = api.Ledger(db, service.runtime)
        caps = api.Limits(10, 48000, 100, 200000)
        policy = api.Policy("test-account", "qwen", caps, caps, api.Price(10000, 30000))
        client.accounting = api.Accounting(meter, (policy,))
        yield client, job, lease, replay, event, clock, meter


def send(client, job, owner):
    return client.dispatch(
        job, owner, expected=client.prepare(job).frozen.fingerprint, check=valid, write=consume
    )


@pytest.mark.parametrize("reason", ["authentication", "rate_limited", "temporary"])
def test_case_T07_confirmed_refusal_waits_without_losing_lease_or_spending(api, connected, reason):
    client, job, lease, replay, event, clock, meter = connected
    calls = []

    def refuse(*args, **kw):
        calls.append(clock.seconds)
        raise api.Unaccepted(reason, retry_after=7)

    client._transport = refuse
    if reason == "authentication":
        with pytest.raises(api.BudgetError, match="authentication"):
            send(client, job, lease)
        with pytest.raises(api.BudgetError, match="authentication"):
            send(client, replace(job, attempt=2), lease)
        assert calls == [0]
    else:
        with pytest.raises(api.Wait) as wait:
            send(client, job, lease)
        assert wait.value.seconds == 7
        clock.seconds = 6
        with pytest.raises(api.Wait) as left:
            send(client, replace(job, attempt=2), lease)
        assert left.value.seconds == 1
        clock.seconds = 7
        with pytest.raises(api.Wait):
            send(client, replace(job, attempt=2), lease)
        assert calls == [0, 7]
    assert not replay.receipts()
    assert meter.balance("甲") == api.Balance(0, 0)
    assert client.service.latest(1).state == "rejected"


def test_case_T07_remote_accepted_before_disconnect_queries_same_call(api, connected):
    from novel.gateway.providers.response import parse_response

    client, job, lease, replay, event, clock, meter = connected
    frames = []

    def lost(*args, **kw):
        frames.extend(replay(*args, **kw))
        raise ConnectionError

    client._transport = lost
    with pytest.raises(ConnectionError):
        send(client, job, lease)
    first = client.service.latest(1)
    assert first.state == "unknown" and meter.balance("甲").held > 0

    def lookup(call):
        assert call == first
        return parse_response(client.prepare(job).wire.route, frames, stream=False, elapsed_ns=2)

    client.accounting = replace(client.accounting, lookup=lookup)
    clock.seconds = 100
    owner = client.service.claim(1, "接管", KEY)
    assert send(client, job, owner).receipt.successors == (2,)
    assert client.service.latest(1).attempt == 1 and len(replay.receipts()) == 1
    assert meter.balance("甲") == api.Balance(0, 301 * 10000 + 61 * 30000)
    replay.finish()


def test_case_T07_unknown_held_late_paid_twice_but_one_delivery(api, connected):
    from novel.gateway.dispatch import DispatchError
    from novel.gateway.providers.response import parse_response

    client, job, lease, replay, event, clock, meter = connected
    req = client.accounting.request(job, client.prepare(job), client.budget)
    frames = []

    def lost(*args, **kw):
        frames.extend(replay(*args, **kw))
        raise ConnectionError

    client._transport = lost
    with pytest.raises(ConnectionError):
        send(client, job, lease)
    a = client.service.latest(1)
    retry = replace(job, attempt=2)
    with pytest.raises(DispatchError):
        send(client, retry, lease)
    assert meter.balance("甲").held and a.state == "unknown"
    clock.seconds = 610
    owner = client.service.claim(1, "接管", KEY)
    client.accounting = replace(client.accounting, lookup=lambda _: None, replace_unknown=True)
    # Two complete physical responses in reverse order. The old sender only settles.
    client._transport = lambda *args, **kw: tuple(
        frame.replace(b'"c-2"', b'"c-3"') for frame in frames
    )
    done = send(client, retry, owner)
    assert done.receipt.successors == (2,) and client.service.latest(1).attempt == 2
    assert meter.balance("甲").held > 0
    first = parse_response(client.prepare(job).wire.route, frames, stream=False, elapsed_ns=4)
    meter.settle(req, first.usage)
    assert not client.service.receive(lease, a, "late-only")
    assert len(client.service.recover().receipts) == 2 and send(client, retry, owner) == done
    assert meter.balance("甲") == api.Balance(0, 2 * (301 * 10000 + 61 * 30000))
    replay.finish()


def test_case_T07_second_book_observes_account_retry_window(api, ledger):
    clock, meter = ledger
    p = limit(api)
    a = book(api)
    b = replace(a, book="B", call_id="b" * 64)
    meter.reserve(p, a)
    meter.reject(a, "rate_limited", KEY, retry_after=91)
    clock.seconds = 70
    with pytest.raises(api.Wait) as wait:
        meter.reserve(p, b)
    assert wait.value.seconds == 21
    meter.reserve(replace(p, account="other"), b)


def test_case_T07_expire_before_send_recover_not_sent_without_losing_proof(api, connected):
    from novel.core.runtime import Phase
    from novel.workflow.lease import Lost

    client, job, lease, replay, event, clock, meter = connected

    def expire(e):
        if e.phase == Phase.BEFORE_SEND:
            clock.seconds = 90

    clock.pause = expire
    with pytest.raises(Lost):
        send(client, job, lease)
    assert client.service.latest(1).state == "unknown" and not replay.receipts()
    clock.pause = lambda e: None
    new = client.service.claim(1, "接管", KEY)
    with pytest.raises(api.BudgetError, match="not_sent"):
        send(client, job, new)
    assert client.service.latest(1).state == "rejected" and meter.balance("甲") == api.Balance(0, 0)
    assert not replay.receipts()


def test_case_T07_recover_saved_payload_before_meter_commit(api, connected, monkeypatch):
    client, job, lease, replay, event, clock, meter = connected

    def crash(*args):
        raise InterruptedError

    with monkeypatch.context() as patches:
        patches.setattr(meter, "settle", crash)
        with pytest.raises(InterruptedError):
            send(client, job, lease)
    assert meter.balance("甲").held > 0 and client.service.latest(1).state == "unknown"
    clock.seconds = 100
    new = client.service.claim(1, "接管", KEY)
    assert send(client, job, new).receipt.successors == (2,)
    assert meter.balance("甲") == api.Balance(0, 301 * 10000 + 61 * 30000)
    replay.finish()


def test_case_T07_orphaned_reservation_prior_to_intent_can_be_reclaimed(api, connected):
    client, job, lease, replay, event, clock, meter = connected
    prepared = client.prepare(job)
    client.accounting.admit(job, prepared, client.budget, client.service.runtime)
    assert client.service.latest(1) is None and meter.balance("甲").held
    clock.seconds = 610
    new = client.service.claim(1, "接管", KEY)
    assert send(client, job, new).receipt.successors == (2,)
    assert meter.balance("甲") == api.Balance(0, 301 * 10000 + 61 * 30000)
    replay.finish()


def test_case_T07_books_cannot_outspend_submission_limit(api, run, tmp_path):
    prepare, _, service, _ = run
    client, job, lease, replay, event = prepare()
    service.db.write(
        lambda c: (
            c.execute(
                "INSERT INTO submissions(book_id,request_id,input_sha256,manifest,budget_fen,task_id) VALUES(?,?,?,?,?,?)",
                ("甲", "提交", "d" * 64, b"{}", 1, 1),
            ).rowcount
        )
    )
    from novel.gateway.dispatch import Gateway

    restricted = Gateway(client.config, service, client.authority, replay, 100)
    assert restricted.budget == 1
