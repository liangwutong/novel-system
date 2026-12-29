"""T10. Actual book-scoped synthetic probes through the native HTTP codec, in memory."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from novel.gateway.dispatch import DispatchError
from novel.gateway.profiles import live
from novel.gateway.profiles.registry import ProfileError
from novel.prompts.routes import FLASH, PRO
from tests.test_active_examples import KEYS, registered
from tests.test_flash_wire import METER
from tests.test_provider_response import event
from tests.transport.test_active_dispatch import frames

pytestmark = pytest.mark.offline


def intercept(story, profile, monkeypatch, active_evidence, *, drift=False):
    probe, _ = story._probes[profile.mode]
    gw = story.gateway._routes[probe]
    original = gw.prepare
    packets = {}
    sent = []

    def freeze(job):
        packet = original(job)
        assert packet.compiled.purpose == "probe"
        packets[packet.frozen.fingerprint] = packet
        return packet

    def transport(raw, *, fingerprint, verified):
        packet = packets.pop(fingerprint)
        assert verified and raw == packet.frozen.data
        wire = packet.wire
        active_evidence(packet.compiled, wire)
        card = probe.key.card
        assert wire.route.model == (FLASH if card == "W01" else PRO)

        def accept(req):
            assert (
                req.content == wire.body
                and str(req.url) == "https://api.deepseek.com/chat/completions"
            )
            assert req.method == "POST"
            sent.append((packet, req.content))
            if card == "P07":
                answer = '{"章号":1,"行动":"沈禾亲手将原账册交给许川。"}'
                return httpx.Response(
                    200,
                    json=event(FLASH if drift else PRO, answer, "stop", stream=False, usage=METER),
                )
            return httpx.Response(200, content=b"".join(frames(card)))

        async def exercise():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(accept), trust_env=False
            ) as client:
                return await live._exchange(client, wire, "synthetic", 5)

        return asyncio.run(exercise())

    monkeypatch.setattr(gw, "prepare", freeze)
    monkeypatch.setattr(gw, "_transport", transport)
    return sent


def test_case_T10_active_native_modes(tmp_path, monkeypatch, active_evidence):
    def fail(*a, **kw):
        pytest.fail("attempted to construct an online client or read a credential")

    monkeypatch.setattr(live, "_credential", fail)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", fail)
    with registered(tmp_path, monkeypatch, "deepseek") as (story, create, _, tape):
        registry = story.registry
        modes = set()
        for key in ("W01", "W04", KEYS[2]):
            profile = story.profiles[key]
            sent = intercept(story, profile, monkeypatch, active_evidence)
            proof = story.probe(profile, send=True)
            assert proof == story.probe(profile, send=True)
            assert len(sent) == 1 and proof.mode == profile.mode
            assert proof.packet == sent[0][0].frozen.fingerprint
            assert proof.model == profile.route.model
            assert proof.mode not in modes
            modes.add(proof.mode)
            with pytest.raises(ProfileError, match="chapter_boundary"):
                registry.require(profile, 2)
            with pytest.raises(ProfileError, match="profile_changed"):
                registry.require(replace(profile, account="other"), 1)
        assert not tape
        meter, _ = story.gateway.billing(profile.key, profile)
        ledger = meter.ledger
        assert ledger.balance(profile.book_id).settled > 0
        assert ledger.balance(profile.book_id).held == 0
        assert (
            ledger.db.read(
                lambda c: c.execute(
                    "select count(*) from model_attempts where state='settled'"
                ).fetchone()[0]
            )
            == 3
        )
        ledger.runtime.clock.seconds += 86400
        with pytest.raises(ProfileError, match="probe_expired"):
            story.probe(profile)
        registry.invalidate(profile, "daily")
        renewed = story.probe(profile, send=True)
        assert proof.packet != renewed.packet and len(sent) == 2
        # Candidate receiver must have its own capability before a migration.
        old, _ = story._probes[profile.mode]
        other = replace(old, receiver=replace(old.receiver, retention_seconds=7200))
        assert other.mode != old.mode
        registry.freeze(other, 1)
        with pytest.raises(ProfileError, match="probe_required"):
            registry.db.read(lambda c: registry._cap(c, other, 0))
        assert story.probe(profile) == renewed
        base, ext = create(KEYS[2])
        formal = story.bind(replace(base, external=ext))
        packet = story.gateway.prepare(formal)
        assert packet.compiled.reading and packet.compiled.purpose == "planning"
        with pytest.raises(PermissionError):
            story.gateway.prepare(replace(formal, profile=old, purpose="probe"))
        assert len(sent) == 2


def test_case_T10_active_incompatible_probe_pauses_only_mode(
    tmp_path, monkeypatch, active_evidence
):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, _, _, _):
        planner = story.profiles[KEYS[2]]
        wrong = intercept(story, planner, monkeypatch, active_evidence, drift=True)
        with pytest.raises(DispatchError, match="wrong_model"):
            story.probe(planner, send=True)
        story.registry.invalidate(planner, "resume")
        with pytest.raises(ProfileError, match="profile_paused"):
            story.probe(planner, send=True)
        assert len(wrong) == 1
        writer = story.profiles["W04"]
        with pytest.raises(ProfileError, match="probe_required"):
            story.probe(writer)
        assert (
            story.gateway.billing(planner.key, planner)[0].ledger.balance(planner.book_id).held > 0
        )


def test_case_T10_active_daily_renew_reuses_only_current_receipt(
    tmp_path, monkeypatch, active_evidence
):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, _, _, _):
        writer = story.profiles["W04"]
        sent = intercept(story, writer, monkeypatch, active_evidence)
        clock = story.registry.clock
        first = story.probe(writer, send=True)
        clock.seconds += 86399
        assert story.probe(writer, send=True) == first
        clock.seconds += 1
        with pytest.raises(ProfileError, match="probe_expired"):
            story.probe(writer)
        with pytest.raises(ProfileError, match="probe_expired"):
            story.registry.require(writer, 1)
        assert len(sent) == 1
        renewed = story.probe(writer, send=True)
        assert renewed.issued == first.expires
        assert renewed.mode == first.mode and renewed.profile == first.profile
        assert renewed.packet != first.packet and renewed.receipt_id != first.receipt_id
        assert story.probe(writer, send=True) == renewed and len(sent) == 2
        story.registry.invalidate(writer, "revoked")
        clock.seconds += 86400
        with pytest.raises(ProfileError, match="profile_paused"):
            story.probe(writer, send=True)
        assert len(sent) == 2


def test_case_T10_active_daily_future_receipt_does_not_renew(
    tmp_path, monkeypatch, active_evidence
):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, _, _, _):
        writer = story.profiles["W04"]
        sent = intercept(story, writer, monkeypatch, active_evidence)
        clock = story.registry.clock
        clock.seconds += 60
        first = story.probe(writer, send=True)
        clock.seconds -= 1
        with pytest.raises(ProfileError, match="probe_not_yet_valid"):
            story.probe(writer, send=True)
        clock.seconds += 1
        assert story.probe(writer) == first and len(sent) == 1


def test_case_T10_active_daily_reopen_between_receipt_and_issue(
    tmp_path, monkeypatch, active_evidence
):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, _, _, _):
        writer = story.profiles["W04"]
        sent = intercept(story, writer, monkeypatch, active_evidence)

        def crash(*_):
            raise InterruptedError("lost_issue")

        with monkeypatch.context() as fault:
            fault.setattr(story.registry, "issue", crash)
            with pytest.raises(InterruptedError, match="lost_issue"):
                story.probe(writer, send=True)
        story.registry.clock.seconds += 86400
        with pytest.raises(ProfileError, match="probe_required"):
            story.probe(writer)
        assert len(sent) == 1
        renewed = story.probe(writer, send=True)
        assert renewed.packet == sent[1][0].frozen.fingerprint
        assert renewed.issued == story.registry.clock.utc_now()
        assert story.probe(writer) == renewed and len(sent) == 2


def test_case_T10_active_daily_another_worker_renewed(tmp_path, monkeypatch, active_evidence):
    with registered(tmp_path, monkeypatch, "deepseek") as (story, _, _, _):
        writer = story.profiles["W04"]
        sent = intercept(story, writer, monkeypatch, active_evidence)
        story.probe(writer, send=True)
        story.registry.clock.seconds += 86400
        # Interleave a successful renewal after the stale read, before retirement.
        check = story.registry.require
        renewed = []

        def interleave(*args, **kwargs):
            try:
                return check(*args, **kwargs)
            except ProfileError as exc:
                assert str(exc) == "probe_expired"
                monkeypatch.setattr(story.registry, "require", check)
                renewed.append(story.probe(writer, send=True))
                raise

        monkeypatch.setattr(story.registry, "require", interleave)
        assert story.probe(writer, send=True) == renewed[0]
        assert story.probe(writer) == renewed[0] and len(sent) == 2
