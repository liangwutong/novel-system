"""I03 asks for commission evidence under its own read scope."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.dispatch import replay_gateway
from novel.core.runtime import Phase
from novel.gateway.dispatch.authority import Authority
from tests.test_gateway_approval import GRANT, URLS, digest, encode
from tests.test_gateway_tools import ask, key
from tests.test_gateway_tools import env as env

pytestmark = pytest.mark.offline


@pytest.fixture
def cfg(tmp_path):
    base, conf = tmp_path / "base.toml", tmp_path / "run.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    conf.write_text('space="replay"\nbudget_fen=100\npurposes=["summary"]')
    return load_config(conf, base=base, environ={})


class Fixed:
    def __init__(self, runtime):
        self.runtime = runtime
        self.expected = [ask(-1, 1), {"决定": "继续"}]

    def __call__(self, data, *, fingerprint, verified):
        assert verified and digest(data) == fingerprint
        raw = json.loads(data)
        assert raw["locator"]["mode"] == "I03" and raw["locator"]["card"] == "B03"
        assert raw["context"]["tools"] == ["回读原段"]
        assert "后续私密" not in raw["body"]
        return (
            encode(
                dict(
                    id="fixed",
                    model="deepseek-flash",
                    usage={"prompt_tokens": 75, "completion_tokens": 32},
                    choices=[
                        dict(
                            message={
                                "role": "assistant",
                                "content": encode(self.expected.pop(0)).decode(),
                            },
                            finish_reason="stop",
                        )
                    ],
                )
            ),
        )


@pytest.mark.parametrize("interrupt", ["tool_open", "dispatch", "tool_read", None])
def test_case_T06_independent_read_interruption_reuses_decision(env, cfg, interrupt):
    _, broker, q, _ = env
    q = replace(
        q, host="I03", receiver=replace(q.receiver, provider="deepseek"), allowed=("回读原段",)
    )
    service = broker.service
    replay = Fixed(service.runtime)
    gw = replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=replay)

    def claim(task):
        return service.claim(task, "取证", key(task))

    lease = claim(1)
    clock = service.runtime.clock
    if interrupt:

        def pause(event):
            if event.phase == Phase.AFTER_COMMIT and event.key.operation == interrupt:
                raise InterruptedError

        clock.pause = pause
        with pytest.raises(InterruptedError):
            broker.inquire(q, lease, gw, claim)
        clock.pause = lambda _: None
        clock.seconds = 100
        lease = None
    result = broker.inquire(q, lease, gw, claim)
    assert result.action == "回读原段" and result.lease.task_id == 1
    assert [f.citation.quote for f in result.findings] == ["沈禾到门前。", "许川伸手。"]
    more = replace(q, request=replace(q.request, task_id=3, request_id="复核3"))
    done = broker.inquire(more, result.lease, gw, claim)
    assert done.action == "继续" and not done.findings and done.lease.task_id == 1
    assert not replay.expected


def test_case_T06_recovery_cannot_claim_parent_with_another_request(env, cfg):
    _, broker, q, _ = env
    q = replace(
        q, host="I03", receiver=replace(q.receiver, provider="deepseek"), allowed=("回读原段",)
    )
    service = broker.service
    replay = Fixed(service.runtime)
    replay.expected = [{"决定": "继续"}]
    gw = replay_gateway(cfg, service, Authority(lambda *_: GRANT), replay=replay)

    def claim(task):
        return service.claim(task, "取证", key(task))

    assert broker.inquire(q, claim(1), gw, claim).action == "继续"
    service.runtime.clock.seconds = 100
    other = replace(q, request=replace(q.request, request_id="别次请求"))
    with pytest.raises(ValueError, match="wrong_turn"):
        broker.inquire(other, None, gw, claim)
    assert broker.inquire(q, None, gw, claim).lease.task_id == 1
