"""Recover a writer's limited inquiry after the authorized paragraph has been opened."""

import json
from dataclasses import replace

import pytest

from novel.core.material import Request
from novel.core.runtime import Phase
from novel.gateway.dispatch import Gateway
from novel.gateway.schema import ReplySchema
from novel.prompts.routes import FLASH
from tests.test_active_tools import cfg as cfg
from tests.test_flash_wire import METER
from tests.test_gateway_approval import A
from tests.test_memory_inquiry import BOOK, COPY, LAST, ORIGINAL, batch, left, more, ok
from tests.test_memory_inquiry import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("source", ["writer"], indirect=True)
def test_case_H02_active_resume_limited_view_and_rebind_writer(
    source, active_evidence, monkeypatch
):
    inquiry, tape, topic = source
    send = Gateway._send
    modes = []

    def capture(self, job, lease, packet, prior):
        active_evidence(packet.compiled, packet.wire)
        assert packet.wire.key.card == "W02"
        modes.append(packet.wire.key.mode)
        body = json.loads(packet.wire.body)
        assert body["model"] == FLASH and body["reasoning_effort"] == "low"
        assert "tools" not in body and not body["stream"]
        assert COPY not in packet.compiled.user and LAST not in packet.compiled.user
        assert (ORIGINAL in packet.compiled.user) == (packet.wire.key.mode == "review")
        return send(self, job, lease, packet, prior)

    respond = type(tape).__call__

    def metered(self, raw, **kw):
        (frame,) = respond(self, raw, **kw)
        return (json.dumps(json.loads(frame) | {"usage": METER}).encode(),)

    monkeypatch.setattr(type(tape), "__call__", metered)
    monkeypatch.setattr(Gateway, "_send", capture)
    q = (topic(4, "原件"),)
    tape.expected = [batch(more(4, "原件"), action="查本书"), batch(ok(4, 1, 1, ORIGINAL))]
    clock = tape.runtime.clock

    def stop(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "inquiry_read":
            raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(clock, "pause", stop)
        with pytest.raises(InterruptedError):
            inquiry.run(11, "前提", q)
    assert modes == ["main"] and left(inquiry) == 1
    clock.seconds += 100
    result = inquiry.run(11, "前提", q)
    assert result.action == "reapprove" and left(inquiry) == 1
    job = replace(
        A,
        request=Request(BOOK, "series", 72, "执笔", inquiry.gateway.committer.current(), {}),
        schema=ReplySchema(A.schema.key),
        receiver=replace(A.receiver, provider="deepseek"),
        blocks=(),
        chapter=2,
        cutoff=1,
        moment=3,
        viewpoint="老方",
    )
    assert [b.text for b in result.for_writer(job).blocks] == [ORIGINAL]
    with pytest.raises(ValueError, match="wrong_handoff"):
        result.for_writer(replace(job, viewpoint="阿柳"))
    assert inquiry.run(11, "前提", q) == result
    assert modes == ["main", "review"] and len(tape.sent) == 2 and not tape.expected
