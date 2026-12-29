"""MB. Exercise public handoffs and the exact outgoing body without a live client."""

import asyncio
import json

import httpx
import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import RightsError
from novel.gateway.dispatch import journal
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles.live import _exchange
from novel.workflow import graph
from tests.test_gateway_tools import cfg as cfg
from tests.test_gateway_tools import decision_vector, key
from tests.test_gateway_tools import env as env
from tests.test_writing_receive import TEXT, approve, claim
from tests.test_writing_receive import api as api
from tests.test_writing_receive import setup as setup
from tests.transport import Replay
from tests.transport.test_dispatch import PINS, consume, valid, vector
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


@pytest.mark.usefixtures("archived_plan")
def test_case_MB_evidence_child_and_permission_loss(cfg, env):
    _, broker, q, rights = env
    service = broker.service
    turn = broker.open(q, service.claim(1, "查证", key(1)))
    data, deps, expected = decision_vector()
    transport = Replay(
        service.runtime,
        data,
        "6fcaaaf3f554f638ecc38ff8cc638144371af1b6bb58628ea25736929c350385",
        dependencies=deps,
    )
    client = replay_gateway(cfg, service, Authority(lambda *_: "c" * 64), replay=transport)
    lease = service.claim(2, "原段", key(2))

    def send():
        return client.dispatch(
            turn.job, lease, expected=expected, check=turn.check, write=turn.write
        )

    assert send() == send() and len(transport.receipts()) == 1
    assert journal.load(service.db, service.latest(2)).status == "accepted"
    parent = service.claim(1, "接续", key(1))
    rights[0] = None
    with pytest.raises(PermissionError):
        broker.resolve(q, parent)
    rights[0] = "a" * 64
    found = broker.resolve(q, parent)
    assert [f.citation.quote for f in found] == ["沈禾到门前。", "账册在手。", "许川伸手。"]
    transport.finish()


def test_case_MB_structural_failure_does_not_release_successor(run):
    gateway, job, lease, *_ = run[0]()
    _, _, _, bundle, deps, _ = vector("I01")
    assert digest(bundle) == PINS["I01"]
    data = json.loads(bundle)
    event = data["events"][0]
    frame = json.loads(event["frames"][0])
    frame["choices"][0]["message"]["content"] = '{"段号":"一","引句":"错件"}'
    event["frames"] = [encode(frame).decode()]
    raw = encode(data)
    replay = Replay(run[2].runtime, raw, digest(raw), dependencies=deps)
    gateway._transport = replay
    with pytest.raises(PermissionError, match="schema_error"):
        gateway.dispatch(job, lease, expected=event["sha256"], check=valid, write=consume)
    assert [step.action for step in run[2].recover().tasks] == ["blocked", "waiting"]
    replay.finish()


@pytest.mark.parametrize("case", ["main", "cut", "withdraw"])
def test_case_MB_outgoing_review_actual_body_and_successor(case, setup):
    gw, prepare, replay, ext = setup(case)
    service = gw.service
    if case == "main":
        service.db.write(
            lambda c: graph.add(
                c,
                service.book,
                "离线",
                (graph.Task(4, "check", "s1", "收稿", "核原稿"),),
                (graph.Edge(4, 2),),
            )
        )
    if case == "withdraw":
        old = prepare(external=ext)
        approve(gw, old)
        ext.reader.authority.revoke(ext.selections[0].grant)
    draft = prepare()
    lease = claim(gw, 2)
    if case == "withdraw":
        with pytest.raises(RightsError):
            old.submit(gw, lease)
    with pytest.raises(PermissionError, match="missing_approval"):
        draft.submit(gw, lease)
    assert service.latest(2) is None
    approve(gw, draft, 3 if case == "withdraw" else 1)
    packet = gw.prepare(draft.job)
    sent = []

    def intercept(data, *, fingerprint, verified):
        frames = replay(data, fingerprint=fingerprint, verified=verified)

        def handler(request):
            body = request.content
            assert body == json.loads(data)["body"].encode()
            assert set(json.loads(body)) == {
                "model",
                "messages",
                "reasoning_effort",
                "max_completion_tokens",
                "stream",
                "stream_options",
            }
            assert "灯亮。" not in body.decode() and "私有依据" not in body.decode()
            sent.append(digest(body))
            return httpx.Response(200, content=b"".join(frames))

        async def exchange():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler), trust_env=False
            ) as http:
                return await _exchange(http, packet.wire, "synthetic", 5)

        return asyncio.run(exchange())

    gw._transport = intercept
    if case == "cut":
        with pytest.raises(PermissionError, match="interrupted"):
            draft.submit(gw, lease)
        assert service.latest(2).state == "fragment"
    else:
        result = draft.submit(gw, lease)
        assert draft.submit(gw, lease) == result
        assert journal.load(service.db, service.latest(2)).result.reply.content == TEXT
        if case == "main":
            assert service.recover().tasks[-1].action == "execute"
        else:
            assert draft.read_trial(gw, result) == TEXT
    rows = service.db.read(
        lambda c: c.execute("SELECT count(*) FROM writing_candidates").fetchone()[0]
    )
    assert rows == int(case != "cut") and sent == [digest(packet.wire.body)]
    replay.finish()
