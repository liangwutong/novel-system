"""T10. No actual client construction or credential lookup, even with a live profile."""

import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.transport import transport_for
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, Balance, Ledger, Limits, Policy, Price, Unaccepted
from novel.storage.sqlite import Database
from tests.test_profile_registry import station as station
from tests.transport.test_dispatch import consume, valid
from tests.transport.test_dispatch import run as run

pytestmark = pytest.mark.offline


def policy(p):
    caps = Limits(10, 90000, 100, 200000)
    return Policy(p.account, p.route.provider, caps, caps, Price(10000, 30000))


@pytest.fixture
def live_setup(tmp_path, station):
    from novel.gateway.profiles.live import Grant

    _, p, _ = station
    accounts = {"development": 101, "replay": 102, "production": 103, "live": os.geteuid()}
    base = tmp_path / "accounts.toml"
    base.write_text("[accounts]\n" + "\n".join(f"{k}={v}" for k, v in accounts.items()))
    target = tmp_path / "target.toml"
    target.write_text(
        'space="live"\npurposes=["probe"]\nbudget_fen=100\n[endpoints]\nkimi="' + p.endpoint + '"'
    )
    cfg = load_config(target, base=base, environ={})
    p = replace(
        p,
        scope=Scope(cfg.space, cfg.subject, cfg.fingerprint),
        credential_ref=cfg.gateway.endpoints[0].credential_ref,
    )
    grant = Grant(p, policy(p), 50, datetime.now(UTC) + timedelta(minutes=5), "a" * 64)
    return cfg, grant


def test_case_T10_no_live_construction_in_offline_process(monkeypatch, live_setup):
    from novel.gateway.profiles import live

    cfg, grant = live_setup

    def forbidden(*args, **kwargs):
        pytest.fail("offline runs must not access the keychain, approve a grant or build a client")

    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    monkeypatch.setenv("MOONSHOT_API_KEY", "unusable")
    monkeypatch.setattr(live, "_credential", forbidden)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", forbidden)
    for options in (
        {},
        {"grant": grant, "active": forbidden},
        {"replay": forbidden, "grant": grant, "active": forbidden},
    ):
        with pytest.raises(PermissionError, match="live_disabled"):
            transport_for(cfg, **options)
    with pytest.raises(PermissionError):
        live.LiveTransport(cfg, grant, forbidden)


def test_case_T10_single_grant_requires_live_scope_exact_profile_and_current_permission(
    live_setup, station
):
    cfg, g = live_setup
    p = g.profile
    g.verify(cfg, p, lambda _: True)
    for altered in [
        replace(p, book_id="乙"),
        replace(p, purpose="writer"),
        replace(p, account="other"),
        replace(p, receiver=replace(p.receiver, cache=True)),
        station[1],
    ]:
        with pytest.raises(PermissionError):
            g.verify(cfg, altered, lambda _: True)
    for changed in [
        dict(budget_fen=0),
        dict(expires=datetime.now(UTC)),
        dict(evidence=""),
        dict(policy=replace(g.policy, account="other")),
        dict(profile=replace(p, endpoint="https://unlisted.example")),
    ]:
        with pytest.raises(PermissionError):
            bad = replace(g, **changed)
            bad.verify(cfg, bad.profile, lambda _: True)
    with pytest.raises(PermissionError):
        g.verify(cfg, p, lambda _: False)
    with pytest.raises(PermissionError):
        g.verify(replace(cfg, budget_fen=10), p, lambda _: True)


def test_case_T10_probe_only_no_material_or_business_override(station, run, tmp_path):
    r, p, _ = station
    prepare, _, service, _ = run
    gateway, job, lease, replay, _ = prepare("W04")
    gateway.registry = r
    r.freeze(p, 1)
    with Database(tmp_path / "probe.db", subject=p.scope.subject) as db:
        meter = Ledger(db, service.runtime)
        gateway.accounting = Accounting(meter, (policy(p),))
        with pytest.raises(PermissionError, match="missing_profile"):
            gateway.prepare(job)
        job = replace(job, profile=p)
        for altered in (
            replace(job, external=object()),
            replace(job, chapter=1),
            replace(job, blocks=(replace(job.blocks[0], text="试写本章"), *job.blocks[1:])),
            replace(job, purpose="writer"),
            replace(job, profile=replace(p, account="other")),
            replace(job, focus="附加材料"),
            replace(job, profile=replace(p, endpoint="https://unlisted.example")),
        ):
            with pytest.raises(PermissionError):
                gateway.prepare(altered)
        # A fixed vector without this profile must not match. No fallback, no business receipt.
        with pytest.raises(LookupError):
            gateway.dispatch(
                job,
                lease,
                expected=gateway.prepare(job).frozen.fingerprint,
                check=valid,
                write=consume,
            )
        assert not replay.receipts() and meter.balance("甲").held > 0


def test_case_T10_intercept_meter_and_duplicate_commit(station, run, tmp_path):
    from tests.test_profile_registry import _deliver

    r, p, _ = station
    service = run[2]
    with Database(tmp_path / "meter.db", subject=p.scope.subject) as db:
        meter = Ledger(db, service.runtime)
        packet, result = _deliver(station, run, accounting=Accounting(meter, (policy(p),)))
        assert meter.balance("甲") == Balance(0, 45 * 10000 + 6 * 30000)
        assert r.issue(p, packet, result).model == p.version


@pytest.mark.parametrize(
    "status,reason",
    [
        (401, "authentication"),
        (403, "permission"),
        (429, "rate_limited"),
        (307, None),
        (503, None),
        (200, None),
    ],
)
def test_case_T10_mock_http_exact_payload_no_retry_or_redirect(run, status, reason):
    from novel.gateway.profiles.live import _exchange

    gateway, job, *_ = run[0]("W04")
    wire = gateway.prepare(job).wire
    seen = []

    def handle(request):
        assert request.content == wire.body and str(request.url) == wire.url
        assert request.headers["authorization"] == "Bearer synthetic"
        seen.append(1)
        return httpx.Response(
            status,
            headers={"location": "https://unlisted.example", "retry-after": "12"},
            content=b'{"demo":true}',
        )

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle), trust_env=False
        ) as client:
            return await _exchange(client, wire, "synthetic", 5)

    if reason:
        with pytest.raises(Unaccepted) as e:
            asyncio.run(exercise())
        assert e.value.reason == reason
        if status == 429:
            assert e.value.retry_after == 12
    elif status == 200:
        assert asyncio.run(exercise()) == (b'{"demo":true}',)
    else:
        with pytest.raises(ConnectionError):
            asyncio.run(exercise())
    assert seen == [1]


def test_case_T10_sse_drops_unterminated_event(run):
    from novel.gateway.profiles.live import _exchange

    gateway, job, *_ = run[0]("W04")
    wire = gateway.prepare(replace(job, stream=True)).wire

    def handle(request):
        return httpx.Response(200, content=b':ping\r\n\r\ndata: {"line":1}\r\n\r\ndata: [DONE]')

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle), trust_env=False
        ) as client:
            return await _exchange(client, wire, "synthetic", 5)

    assert asyncio.run(exercise()) == (b'data: {"line":1}',)


def test_case_T10_wrong_model_receipt_halts_mode_and_preserves_hold(station, run, tmp_path):
    from novel.gateway.dispatch import DispatchError

    r, p, _ = station
    gateway, job, lease, *_ = run[0]("W04")
    gateway.registry = r
    r.freeze(p, 1)
    job = replace(job, profile=p)
    gateway._transport = lambda *_a, **_k: (b'{"id":"other","model":"wrong"}',)
    with Database(tmp_path / "hold.db", subject=p.scope.subject) as db:
        meter = Ledger(db, run[2].runtime)
        gateway.accounting = Accounting(meter, (policy(p),))
        with pytest.raises(DispatchError, match="wrong_model"):
            gateway.dispatch(
                job,
                lease,
                expected=gateway.prepare(job).frozen.fingerprint,
                check=valid,
                write=consume,
            )
        assert meter.balance(p.book_id).held > 0
        with pytest.raises(PermissionError, match="profile_paused"):
            r.require(p, 0)


def test_case_T10_revocation_at_transport_is_a_definite_local_refusal(monkeypatch, live_setup, run):
    from novel.gateway.profiles import live

    cfg, g = live_setup
    # Even a previously assembled transport must recheck the run identity before any secret access.
    terminal = object.__new__(live.LiveTransport)
    terminal.config, terminal.grant, terminal.active = cfg, g, lambda _: True
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    monkeypatch.setattr(live, "_credential", lambda _: pytest.fail("key lookup"))
    gateway, job, *_ = run[0]("W04")
    with pytest.raises(Unaccepted, match="permission"):
        terminal.send(g.profile, gateway.prepare(job).wire, g.expires)
