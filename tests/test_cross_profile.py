"""T10. W01 inspects the writer's own sealed request without spending on that account."""

import json
from dataclasses import replace

import pytest

from novel.gateway.budget import Accounting, Balance, Ledger, Limits, Policy, Price
from novel.gateway.dispatch import Gateway
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.storage.sqlite import Database
from tests.test_gateway_approval import (
    BASIS,
    LIMITS,
    PINS,
    REVIEWER,
    URLS,
    WRITER,
    A,
    bundle,
    claim,
    digest,
    encode,
    request,
    submit,
)
from tests.test_gateway_approval import setup as setup
from tests.transport import Replay

pytestmark = pytest.mark.offline


def split_replay(runtime):
    # Keep T11's independently frozen messages. Only the two budgets and the
    # resulting hash of the reviewed packet change.
    raw, deps = bundle("history")
    assert digest(raw) == PINS["history"]
    data = json.loads(raw)
    data["events"] = data["events"][:2]
    audit, write = data["events"]
    write["request"]["context"]["budget"] = 85
    write["sha256"] = digest(encode(write["request"]))
    audit["request"]["context"].update(budget=55, review_items=[write["sha256"]])
    audit["sha256"] = digest(encode(audit["request"]))
    raw = encode(data)
    return Replay(runtime, raw, digest(raw), dependencies=deps)


@pytest.fixture
def pair(archived_plan, setup, tmp_path):
    from novel.gateway.profiles.registry import Registry

    base, approval, *_ = setup("single")
    service = base.service
    replay = split_replay(service.runtime)
    caps = Limits(10, 90000, 100, 200000)
    writer = Policy("work", "kimi", caps, caps, Price(5000, 12000))
    review = Policy("check", "deepseek", caps, caps, Price(3000, 7500))

    def connect(policy, budget, registry, **links):
        return Gateway(
            base.config,
            service,
            base.authority,
            replay,
            budget,
            approval=approval,
            accounting=Accounting(meter, (policy,)),
            registry=registry,
            **links,
        )

    def pair(*, profiles):
        registry = Registry(service) if profiles else None
        sender = connect(writer, 85, registry)
        audit = connect(review, 55, registry, writer_gateway=sender)
        return sender, audit, replay, meter

    with Database(tmp_path / "catalog.db", subject=service.runtime.scope.subject) as db:
        meter = Ledger(db, service.runtime)
        yield pair


def test_case_T10_target_compilation_uses_actual_account_and_immutable_profile(pair):
    from novel.gateway.approval.document import Verdicts
    from novel.gateway.profiles.registry import Profile

    writer, reviewer, replay, meter = pair(profiles=True)

    def profile(who, account, purpose, reply):
        template = load_registry().resolve(reply.key)
        p = Profile(
            writer.service.runtime.scope,
            "甲",
            reply.key,
            template.route,
            who,
            URLS[who.provider],
            account,
            purpose,
            template.digest,
            digest(reply.output_format.encode()),
            template.route.model,
        )
        writer.registry.freeze(p, 1, authorization="a" * 64)
        return p

    job = replace(A, profile=profile(WRITER, "work", "writer", A.schema))
    audit = profile(REVIEWER, "check", "review", ReplySchema(RoundKey("W01"), Verdicts))
    with pytest.raises(PermissionError, match="profile_account"):
        reviewer.prepare(job)
    batch = reviewer.approval.prepare(
        reviewer, request(1), (job,), limits=LIMITS, basis=BASIS, profile=audit
    )
    expected = writer.prepare(job)
    assert batch.job.review_items == ((job, expected),)
    frozen = json.loads(reviewer.prepare(batch.job).frozen.data)["context"]
    assert frozen["budget"] == 55 and frozen["review_items"] == [expected.frozen.fingerprint]
    assert json.loads(expected.frozen.data)["context"]["budget"] == 85
    with pytest.raises(PermissionError, match="probe_required"):
        batch.submit(reviewer, claim(reviewer, 1))
    assert not replay.receipts() and meter.balance("甲") == Balance(0, 0)


def test_case_T10_two_accounts_review_and_write_charge_separately(pair):
    writer, reviewer, replay, meter = pair(profiles=False)
    batch = reviewer.approval.prepare(reviewer, request(1), (A,), limits=LIMITS, basis=BASIS)
    lease = claim(writer, 2)
    with pytest.raises(PermissionError, match="missing_approval"):
        submit(writer, A, lease)
    assert not replay.receipts() and meter.balance("甲") == Balance(0, 0)
    batch.submit(reviewer, claim(reviewer, 1))
    assert writer.service.latest(2) is None and len(replay.receipts()) == 1
    review_fee = 55 * 3000 + 24 * 7500
    assert meter.balance("甲") == Balance(0, review_fee)
    result = submit(writer, A, lease)
    assert submit(writer, A, lease) == result
    assert meter.balance("甲") == Balance(0, review_fee + 55 * 5000 + 24 * 12000)
    replay.finish()
