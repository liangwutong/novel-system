"""Exercise only the grant predicate, never a client, keychain or transport."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from novel.bootstrap.config import load_config
from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.budget import Limits, deepseek_policy
from novel.gateway.profiles.live import Grant
from novel.gateway.profiles.registry import Profile
from novel.prompts import RoundKey, load_registry

pytestmark = pytest.mark.offline


def test_case_T10_active_cache_real_receiver_claims(tmp_path):
    accounts = tmp_path / "accounts.toml"
    uid = os.geteuid()
    accounts.write_text(
        f"[accounts]\nlive={uid}\nproduction={uid + 1}\nreplay={uid + 2}\ndevelopment={uid + 3}\n"
    )
    source = tmp_path / "simulation.toml"
    source.write_text(
        'space="live"\npurposes=["writer"]\nbudget_fen=1\n'
        '[endpoints]\ndeepseek="https://api.deepseek.com"\n'
    )
    cfg = load_config(source, base=accounts, environ={})
    endpoint = cfg.gateway.endpoints[0]
    template = load_registry().resolve(RoundKey("W04"))
    profile = Profile(
        Scope(cfg.space, cfg.subject, cfg.fingerprint),
        "自拟",
        template.key,
        template.route,
        Receiver("W04", "deepseek", "cn", None, True, True),
        endpoint.base_url,
        "offline-fixture",
        "writer",
        template.digest,
        sha256(b"").hexdigest(),
        template.route.model,
        stream=True,
        credential_ref=endpoint.credential_ref,
    )
    caps = Limits(10, 90000, 100, 200000)
    policy = deepseek_policy(profile.route.model, caps, caps, account=profile.account)
    grant = Grant(profile, policy, 1, datetime.now(UTC) + timedelta(minutes=1), "a" * 64)
    grant.verify(cfg, profile, lambda _: True)
    for seconds, cache in ((0, False), (60, False), (0, True)):
        receiver = replace(profile.receiver, retention_seconds=seconds, cache=cache)
        invalid = replace(profile, receiver=receiver)
        with pytest.raises(PermissionError, match="grant_denied"):
            replace(grant, profile=invalid).verify(cfg, invalid, lambda _: True)

    from novel.bootstrap.transport import transport_for
    from novel.gateway.budget import flash_policy
    from novel.prompts.routes import FLASH

    # A historical tariff and the other model's current tariff share the same
    # account reference. Neither covers this Pro profile.
    for other in (
        flash_policy(caps, caps, account=profile.account),
        deepseek_policy(FLASH, caps, caps, account=profile.account),
    ):
        with pytest.raises(PermissionError, match="grant_denied"):
            replace(grant, policy=other).verify(cfg, profile, lambda _: True)
    with pytest.raises(PermissionError, match="grant_denied"):
        grant.verify(cfg, profile, lambda _: False)
    with pytest.raises(PermissionError, match="grant_denied"):
        replace(grant, expires=datetime.now(UTC)).verify(cfg, profile, lambda _: True)

    def forbidden(*args):
        pytest.fail("offline branch consulted a live grant")

    with pytest.raises(PermissionError, match="live_disabled"):
        transport_for(cfg, grant=grant, active=forbidden)
