"""D02 + T07. Transport refusal is not a second interpretation of the commission."""

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.gateway import budget
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.schema import Reply
from novel.storage.sqlite import Database
from tests.test_commission_extract import (
    GRANT,
    NEGATIVE,
    WHO,
    answer,
    digest,
    encode,
    reference,
    vector,
)
from tests.test_commission_extract import api as api
from tests.test_commission_extract import source as source
from tests.transport import Replay

pytestmark = pytest.mark.offline
COST = 64 * 20 + (350 - 64) * 1000 + 80 * 4000


@pytest.fixture
def account(source, tmp_path):
    _, service, _, _ = source
    caps = budget.Limits(10, 180000, 100, 500000)
    policy = budget.flash_policy(caps, caps, account="test-account")
    with Database(tmp_path / "meter.db", subject=service.runtime.scope.subject) as db:
        yield budget.Accounting(budget.Ledger(db, service.runtime), (policy,))


def attempts(api, source, mode):
    _, service, store, _ = source
    req, prompt, schema = reference(api, service, store, 2)
    text = encode(answer(2)).decode()
    if not mode:
        return [vector(req, prompt, 2, text)]
    if mode == "correction_of":
        bad = chr(96) * 3 + "json\n" + text + "\n" + chr(96) * 3
        follow = schema.receive(prompt, Reply(bad, "stop"), check=lambda _: True).prompt
    else:
        bad = text.replace(NEGATIVE, "可以取回签条。")
        follow = prompt
    first = vector(req, prompt, 2, bad)
    return [first, vector(req, follow, 2, text, first, mode)]


def gateway(source, account, events):
    cfg, service, _, _ = source
    context = events[0]["request"]["context"]
    deps = dict(
        rules="D02",
        models="deepseek-flash",
        materials=digest(encode(context["materials"])),
        protocol=context["contract"],
        prompts=context["template"],
    )
    raw = encode(
        dict(
            schema=1,
            case="D02",
            reviewed=True,
            dependencies=deps,
            initial="intake1",
            assertions=["attempt", "hold"],
            events=events,
        )
    )
    replay = Replay(service.runtime, raw, digest(raw), dependencies=deps)
    return replay, replay_gateway(
        cfg, service, Authority(lambda *_: GRANT), replay=replay, accounting=account
    )


@pytest.mark.parametrize(
    ("mode", "reject_at"),
    [("", 1), ("correction_of", 2), ("reread_of", 2), ("correction_of", 1), ("reread_of", 1)],
)
def test_case_D02_temporary_refusal_retries_only_pending_step(
    source, api, account, mode, reject_at
):
    _, service, store, clock = source
    events = attempts(api, source, mode)
    # A rejected send does not advance step. A later correction must identify
    # the packet actually accepted upstream, even when attempt 1 was refused.
    refused = events[reject_at - 1]["sha256"]
    for i, event in enumerate(events[reject_at - 1 :], start=reject_at):
        request = event["request"]
        request["locator"]["attempt"] += 1
        request["context"]["retry"] += 1
        if i > reject_at:
            request["context"][mode] = events[0]["sha256"]
        event["sha256"] = digest(encode(request))
    replay, client = gateway(source, account, events)
    calls = []

    def refuse_once(data, *, fingerprint, verified):
        calls.append((clock.seconds, fingerprint))
        if len(calls) == reject_at:
            assert fingerprint == refused == digest(data)
            raise budget.Unaccepted("rate_limited", retry_after=7)
        return replay(data, fingerprint=fingerprint, verified=verified)

    client._transport = refuse_once
    worker = api.Extraction(client, store, WHO)
    assert worker.schedule() == (1, 2)
    with pytest.raises(budget.Wait) as wait:
        worker.execute(2)
    assert wait.value.seconds == 7
    assert service.latest(3).state == "rejected"
    assert account.ledger.balance(service.book) == budget.Balance(0, (reject_at - 1) * COST)
    clock.seconds = 6
    other = api.Extraction(client, store, WHO, worker="接管")
    with pytest.raises(budget.Wait) as remaining:
        other.execute(2)
    assert remaining.value.seconds == 1
    assert len(calls) == reject_at and service.latest(3).state == "rejected"
    clock.seconds = 7
    assert other.execute(2)
    assert calls[-1] == (7, events[-1]["sha256"]) and len(calls) == len(events) + 1
    assert other.pending() == (1,) and service.latest(3).attempt == len(calls)
    assert account.ledger.balance(service.book) == budget.Balance(0, len(events) * COST)
    replay.finish()


@pytest.mark.parametrize("mode", ["", "correction_of", "reread_of"])
def test_case_D02_unknown_requires_reconciliation_before_repost(source, api, account, mode):
    _, service, store, clock = source
    events = attempts(api, source, mode)
    replay, client = gateway(source, account, events)
    calls = []

    def disconnect(*args, **kwargs):
        calls.append(clock.seconds)
        frames = replay(*args, **kwargs)
        if len(calls) == len(events):
            raise ConnectionError
        return frames

    client._transport = disconnect
    worker = api.Extraction(client, store, WHO)
    worker.schedule()
    with pytest.raises(ConnectionError):
        worker.execute(2)
    held = account.ledger.balance(service.book)
    assert held.held > 0 and held.settled == (len(events) - 1) * COST
    previous = service.latest(3)
    assert previous.state == "unknown"
    clock.seconds = 610
    with pytest.raises(DispatchError, match="reconcile_required"):
        api.Extraction(client, store, WHO, worker="接管").execute(2)
    assert service.latest(3) == previous and len(calls) == len(events)
    assert account.ledger.balance(service.book) == held
    replay.finish()
