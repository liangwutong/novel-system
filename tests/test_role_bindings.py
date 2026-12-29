"""Static profile selection. Preparing a job does not authorize a transmission."""

from dataclasses import replace

import pytest

from novel.gateway.approval.document import Verdicts
from novel.gateway.profiles.registry import Profile
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from tests.test_cross_profile import pair as pair
from tests.test_gateway_approval import BASIS, LIMITS, REVIEWER, URLS, WRITER, A, digest, request
from tests.test_gateway_approval import setup as setup

pytestmark = pytest.mark.offline


def configured(gateway, who, account, purpose, reply, tools=()):
    template = load_registry().resolve(reply.key)
    profile = Profile(
        gateway.service.runtime.scope,
        gateway.service.book,
        reply.key,
        template.route,
        who,
        URLS[who.provider],
        account,
        purpose,
        template.digest,
        digest(reply.output_format.encode()),
        template.route.model,
        tools=tools,
    )
    gateway.registry.freeze(profile, 1, authorization="f" * 64)
    return profile


def test_case_T10_decision_with_remaining_reads_and_last_decision_have_distinct_bindings(pair):
    from novel.gateway.tools.protocol import Proceed, Read, Return

    _, gateway, _, _ = pair(profiles=True)
    role = replace(REVIEWER, role="B03")
    key = RoundKey("B03", "I03")
    normal = configured(
        gateway, role, "check", "summary", ReplySchema(key, (Proceed, Return, Read)), ("回读原段",)
    )
    exhausted = configured(gateway, role, "check", "summary", ReplySchema(key, (Proceed, Return)))
    assert normal.slot != exhausted.slot
    for p in (normal, exhausted):
        with pytest.raises(PermissionError, match="probe_required"):
            gateway.registry.require(p, 1)
        with pytest.raises(PermissionError, match="profile_changed"):
            gateway.registry.freeze(replace(p, contract="1" * 64), 1, authorization="f" * 64)


def test_case_T10_different_roles_keep_actual_account_and_refuse_unbound_profiles(pair):
    from novel.bootstrap.dispatch import Gateways

    writer, audit, replay, meter = pair(profiles=True)
    w = configured(writer, WRITER, "work", "writer", A.schema)
    r = configured(audit, REVIEWER, "check", "review", ReplySchema(RoundKey("W01"), Verdicts))
    connections = Gateways(((w, writer), (r, audit)))
    write = replace(A, profile=w)
    batch = audit.approval.prepare(
        audit, request(1), (write,), limits=LIMITS, basis=BASIS, profile=r
    )
    assert connections.prepare(write) == writer.prepare(write)
    assert connections.prepare(batch.job) == audit.prepare(batch.job)
    assert connections.service is audit.service
    for bad in (None, r, replace(w, account="wrong"), replace(w, contract="f" * 64)):
        with pytest.raises(PermissionError):
            connections.prepare(replace(write, profile=bad))
    with pytest.raises(PermissionError):
        Gateways(((w, audit), (r, writer)))
    with pytest.raises(PermissionError):
        Gateways(((w, writer), (w, writer)))
    assert not replay.receipts() and meter.balance("甲").held == 0
