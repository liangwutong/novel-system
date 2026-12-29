"""Recovery and scope of the final preparation decision."""

import json
from dataclasses import replace

import pytest

from novel.bootstrap.dispatch import replay_gateway
from novel.core.runtime import Phase
from novel.gateway.dispatch.authority import Authority
from tests.test_gateway_approval import GRANT, encode
from tests.test_gateway_tools import ask, key
from tests.test_gateway_tools import env as env
from tests.test_inquiry import Fixed
from tests.test_inquiry import cfg as cfg

pytestmark = pytest.mark.offline


def test_case_T06_expansion_cannot_cross_permission_or_invent_a_second_candidate():
    from novel.core.rights import Window
    from novel.gateway.tools.expansion import Decline, Expand, check, expand

    data = Expand(决定="扩读原作", 候选号=1, 起段=1, 止段=2, 所缺="前因", 用途="核实同一人")
    limits = dict(
        visible=Window(3, 0, 3, 2), bounds=Window(1, 3, 5, 4), lengths=(10, 2, 2, 8, 9, 3)
    )
    assert expand(data, **limits, round_no=1) == Window(1, 3, 3, 2)
    assert not check(data, **limits, round_no=3)
    back = Decline(决定="退回", 受影响的事="身份", 依据="缺当时记录")
    assert check(back, **limits, round_no=3)
    with pytest.raises(ValueError, match="returned"):
        expand(back, **limits, round_no=1)
    for patch in (dict(候选号=2), dict(起段=4, 止段=6), dict(起段=1, 止段=1), dict(起段=3, 止段=3)):
        assert not check(data.model_copy(update=patch), **limits, round_no=2)


@pytest.mark.parametrize("undo", [False, True, "shared"])
def test_case_T06_gather_all_needs_continue_even_after_second_read(env, cfg, undo):
    _, broker, q, _ = env
    q = replace(
        q, host="I03", receiver=replace(q.receiver, provider="deepseek"), allowed=("回读原段",)
    )
    svc = broker.service
    replay = Fixed(svc.runtime)
    replay.expected = [ask(-1), ask(1), {"决定": "继续"}]
    seen = []

    def serve(data, **kwargs):
        raw = json.loads(data)
        seen.append(raw["context"]["tools"])
        if len(seen) == 3:
            assert not seen[-1] and "沈禾到门前。" in raw["body"] and "许川伸手。" in raw["body"]
            return (
                encode(
                    dict(
                        id="last",
                        model="deepseek-flash",
                        usage={"prompt_tokens": 93, "completion_tokens": 20},
                        choices=[
                            dict(
                                message=dict(
                                    role="assistant", content=encode(replay.expected.pop()).decode()
                                ),
                                finish_reason="stop",
                            )
                        ],
                    )
                ),
            )
        return replay(data, **kwargs)

    class Server:
        runtime = svc.runtime
        __call__ = staticmethod(serve)

    gateway = replay_gateway(cfg, svc, Authority(lambda *_: GRANT), replay=Server())

    def claim(n):
        return svc.claim(n, "取证", key(n))

    if undo == "shared":
        # A prior, separately recovered decision already spent one read in this parent's pool.
        result = broker.inquire(q, claim(1), gateway, claim)
        assert result.action == "回读原段"
        svc.runtime.clock.seconds = 100
        q = replace(q, request=replace(q.request, task_id=3, request_id="other"))
    elif undo:
        clock = svc.runtime.clock

        def pause(event):
            if (
                event.phase == Phase.AFTER_COMMIT
                and event.key.operation == "tool_open"
                and len(seen) == 1
            ):
                raise InterruptedError

        clock.pause = pause
        with pytest.raises(InterruptedError):
            broker.gather(q, gateway, claim)
        clock.pause = lambda _: None
        clock.seconds = 100
        q = replace(q, request=replace(q.request, task_id=4))
    owner, quotes = broker.gather(q, gateway, claim)
    assert owner.task_id == 1 and [v.quote for v in quotes] == ["沈禾到门前。", "许川伸手。"]
    assert len(seen) == 3 and not replay.expected
