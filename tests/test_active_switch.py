"""Two independent D01 books and one restart with only synthetic replay traffic."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap import config, intake
from novel.core.runtime import LogicalKey
from novel.gateway.profiles.registry import ProfileError
from novel.prompts import RoundKey, load_registry
from novel.prompts.routes import ARGON, CARBON, FLASH, PRO, current_plan, model_plan
from tests.test_active_examples import KEYS, registered, review

pytestmark = pytest.mark.offline


def _compile(story, create):
    ds = current_plan() == "deepseek"
    gateway = story.gateway
    roles = {p for p in gateway._routes if p.purpose != "probe"}
    assert not [p.key for p in roles if p.mode not in story._probes]
    assert {p.plan for p in roles} == {current_plan()}
    assert {p.route.model for p in roles} == ({FLASH, PRO} if ds else {ARGON, CARBON})
    writer, ext = create(KEYS[0])
    job = story.bind(replace(writer, external=ext))
    packet = gateway.prepare(job)
    reviewed = review(story, job)
    assert reviewed.job.review_items == ((job, packet),)
    assert "灯亮。" in packet.compiled.user
    assert "L08" in packet.compiled.template.parts
    assert packet.wire.stream
    plan = story.bind(create(RoundKey("P01"))[0])
    verify = story.bind(create(RoundKey("V02", "independent"))[0])
    assert "灯亮。" not in gateway.prepare(verify).compiled.user
    for item in (plan, job, verify, reviewed.job):
        p = item.profile
        assert p.template == load_registry().resolve(p.key, external=p.variant).digest
        sent = gateway.prepare(item)
        route = sent.wire.route
        body = json.loads(sent.wire.body)
        accounting, _ = gateway.billing(p.key, p)
        assert accounting.flash_window is None
        policy = accounting.policy_for(route)
        if ds:
            assert body["model"] == policy.model == (PRO if item in (job, plan) else FLASH)
            assert body["max_tokens"] == route.max_output
            assert body["thinking"]["type"] == ("disabled" if item is job else "enabled")
            assert sent.wire.url == "https://api.deepseek.com/chat/completions"
            if item is not job:
                assert body["response_format"] == {"type": "json_object"}
                assert body["reasoning_effort"] == "high"
        else:
            assert route.model == (ARGON if item is job else CARBON)
            assert policy.provider == "google" and route.model in sent.wire.url
            params = body["generationConfig"]
            assert params["thinkingConfig"]["thinkingLevel"] == route.reasoning.upper()
            assert params["maxOutputTokens"] == route.max_output
    return job, packet, reviewed


def test_case_T10_active_switch_and_restart(tmp_path, monkeypatch):
    assert current_plan() == config.load_config(environ={}).model_plan == "deepseek"
    with registered(tmp_path, monkeypatch, "deepseek", full=True) as (story, create, _, tape):
        job, packet, reviewed = _compile(story, create)
        book = job.request.book_id
        assert not tape
        with model_plan("gemini"):
            with pytest.raises(ProfileError, match="profile_scope"):
                story.gateway.route_for(job.schema.key, job.profile)
            with pytest.raises(ProfileError, match="profile_scope"):
                story.probe("W04")
        with pytest.raises(ProfileError, match="probe_required"):
            story.probe("W04")
        proof = story.probe("W04", send=True)
        story.probe("W01", send=True)
        claim = LogicalKey(f"{book}.task", job.request.run_id, "root", "turn", "main", 18)
        reviewed.submit(story.gateway, story.gateway.service.claim(18, "执行", claim))
        story.gateway.approval.require(job, packet)
        meter, _ = story.gateway.billing(job.schema.key, job.profile)
        balance = meter.ledger.balance(book)
        assert balance.settled > 0 and not balance.held and len(tape) == 3
    with registered(tmp_path, monkeypatch, "gemini", full=True) as (story, create, _, tape):
        alternate, draft, _ = _compile(story, create)
        assert alternate.request.book_id != book and draft.frozen != packet.frozen
        assert alternate.profile.scope.config_fingerprint != job.profile.scope.config_fingerprint
        with pytest.raises(ProfileError, match="probe_required"):
            story.probe("W04")
        with pytest.raises(PermissionError, match="unbound_profile"):
            story.gateway.prepare(job)
        with pytest.raises(PermissionError, match="missing_approval"):
            story.gateway.approval.require(alternate, packet)
        meter, _ = story.gateway.billing(alternate.schema.key, alternate.profile)
        assert not meter.ledger.balance(alternate.request.book_id).settled
        assert meter.ledger.balance(book) == balance
        assert not tape
    assert current_plan() == "deepseek"
    with pytest.raises(intake.IntakeError, match="changed_configuration"):
        with registered(tmp_path, monkeypatch, "deepseek", reopen=True, plan="gemini"):
            pytest.fail("old book accepted another configuration")
    with registered(tmp_path, monkeypatch, "deepseek", reopen=True, full=True) as (
        story,
        create,
        _,
        tape,
    ):
        restored, same, _ = _compile(story, create)
        assert restored.profile == job.profile and same.frozen == packet.frozen
        assert story.probe("W04") == proof
        story.gateway.approval.require(restored, same)
        meter, _ = story.gateway.billing(restored.schema.key, restored.profile)
        assert meter.ledger.balance(book) == balance
        assert not tape


@pytest.mark.parametrize(
    "plan,prefix,effort",
    [("deepseek", "DeepSeekVoice_", "high"), ("gemini", "GeminiVoice_", "medium")],
)
def test_case_T10_active_switch_trial_isolation(tmp_path, monkeypatch, plan, prefix, effort):
    from novel.bootstrap.database import book_database
    from novel.gateway.profiles.registry import Registry
    from novel.prompts.routes import primary
    from novel.workflow.lease import LeaseService

    with registered(tmp_path, monkeypatch, plan) as (story, _, _, sent):
        cfg = config.load_config(tmp_path / f"{plan}.toml", environ={})
        key = RoundKey("W04", "trial")
        route = replace(primary(key), reasoning=effort)
        template = load_registry().resolve(key, route=route)
        trial = replace(story.profiles["W04"], key=key, template=template.digest, route=route)
        with pytest.raises(ProfileError, match="migration_required"):
            story.registry.freeze(trial, 1, authorization="b" * 64)
        assert not replace(trial, book_id="FlashVoice_local").isolated_trial
        trial = replace(trial, book_id=prefix + "local")
        with book_database(cfg, trial.book_id) as db:
            registry = Registry(LeaseService(db, story.gateway.service.runtime))
            registry.freeze(trial, 1, authorization="b" * 64)
            with pytest.raises(ProfileError, match="probe_required"):
                registry.require(trial, 1)
        assert not sent
