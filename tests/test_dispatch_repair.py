"""A correction retains the original task and receives exactly one new provider answer."""

import json

import pytest

from novel.gateway.budget import Accounting, Balance, Ledger, Limits, Policy, Price
from novel.gateway.dispatch import DispatchError, journal
from novel.storage.sqlite import Database
from novel.workflow import graph
from tests.transport.test_dispatch import KEY, consume, valid
from tests.transport.test_dispatch import run as run

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("outcome", ["ok", "changed", "repeated", "revoked", "lost"])
def test_case_T05_format_correction_once_on_same_source(run, tmp_path, outcome):
    prepare, _, service, pins = run
    gateway, job, lease, replay, event = prepare("I01")
    expected = event["sha256"]
    frames = []
    response = json.loads(event["frames"][0])
    original = response["choices"][0]["message"]["content"]

    def send(packet, *, fingerprint, verified):
        assert verified
        frames.append(json.loads(packet))
        current = frames[-1]
        if len(frames) == 1:
            assert replay(packet, fingerprint=fingerprint, verified=verified)
            answer = chr(96) * 3 + "json\n" + original + "\n" + chr(96) * 3
        else:
            assert len(frames) == 2
            assert current["locator"]["attempt"] == 2
            assert current["context"]["url"] == event["request"]["context"]["url"]
            before = json.loads(event["request"]["body"])
            after = json.loads(current["body"])
            assert (
                before["model"] == after["model"]
                and before["response_format"] == after["response_format"]
            )
            assert before["messages"][1]["content"] in after["messages"][1]["content"]
            assert original in after["messages"][1]["content"]
            assert not current["context"]["tools"]
            if outcome == "lost":
                raise ConnectionError("unknown")
            answer = original
            if outcome == "changed":
                answer = original.replace("亲手", "请人")
            if outcome == "repeated":
                answer = chr(96) * 3 + "json\n" + original + "\n" + chr(96) * 3
        response["choices"][0]["message"]["content"] = answer
        return (json.dumps(response).encode(),)

    gateway._transport = send
    with Database(tmp_path / "ledger.db", subject=service.runtime.scope.subject) as db:
        meter = Ledger(db, service.runtime)
        rates = Limits(12, 90000, 100, 400000)
        gateway.accounting = Accounting(
            meter, (Policy("a", "qwen", rates, rates, Price(10000, 30000)),)
        )
        with pytest.raises(DispatchError, match="repair_required"):
            gateway.dispatch(job, lease, expected=expected, check=valid, write=consume)
        replay.finish()
        first = service.latest(1)
        assert journal.load(service.db, first).status == "repair_required"
        assert service.recover().tasks[1].action == "waiting"
        service.db.write(lambda c: graph.resume(c, service.book, 1, "repair"))
        second = service.claim(1, "复验", KEY)

        def fix():
            # A broad business predicate must not enable changing the model decision.
            return gateway.repair(
                job, second, expected=expected, check=lambda _: True, write=consume
            )

        if outcome == "revoked":
            pins.clear()
            with pytest.raises(PermissionError):
                fix()
            assert len(frames) == 1
            return
        if outcome == "lost":
            with pytest.raises(ConnectionError):
                fix()
            with pytest.raises(DispatchError, match="reconcile_required"):
                fix()
            assert meter.balance("甲").held > 0
        elif outcome == "ok":
            delivery = fix()
            assert fix() == delivery
            assert service.recover().tasks[1].action == "execute"
            assert service.latest(1).attempt == 2
            assert delivery.receipt.request_id == job.request.request_id
        else:
            with pytest.raises(DispatchError, match="schema_error"):
                fix()
            assert service.recover().tasks[1].action == "waiting"
            with pytest.raises(PermissionError):
                fix()
        assert len(frames) == 2 and journal.load(service.db, first).status == "repair_required"
        if outcome != "lost":
            assert meter.balance("甲") == Balance(0, 2 * (301 * 10000 + 61 * 30000))


@pytest.mark.parametrize("invalid_again", [True, False])
def test_case_T05_reread_only_failed_original_batch(run, invalid_again):
    gateway, job, lease, replay, event = run[0]("I01")
    service = run[2]
    expected = event["sha256"]
    calls = []

    def send(raw, *, fingerprint, verified):
        packet = json.loads(raw)
        calls.append(packet["locator"]["attempt"])
        if calls == [1]:
            return replay(raw, fingerprint=fingerprint, verified=verified)
        assert packet["context"]["reread_of"] == expected
        assert packet["body"] == event["request"]["body"]
        return (event["frames"][0].encode(),)

    gateway._transport = send
    with pytest.raises(DispatchError, match="schema_error"):
        gateway.dispatch(job, lease, expected=expected, check=lambda _: False, write=consume)
    service.db.write(lambda c: graph.resume(c, service.book, 1, "rebuild"))
    second = service.claim(1, "复读", KEY)

    def repeat():
        return gateway.reread(
            job,
            second,
            expected=expected,
            check=lambda x: not invalid_again and valid(x),
            write=consume,
        )

    if invalid_again:
        with pytest.raises(DispatchError, match="schema_error"):
            repeat()
        assert service.recover().tasks[1].action == "waiting"
        with pytest.raises(PermissionError):
            repeat()
    else:
        assert repeat() == repeat()
        assert service.recover().tasks[1].action == "execute"
    assert calls == [1, 2]
