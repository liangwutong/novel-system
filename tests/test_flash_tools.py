"""Q02 offline protocol vectors. All three provider results are synthetic."""

import json

import pytest

from novel.gateway.providers.response import parse_response
from tests.test_flash_wire import METER, NAME, OFF
from tests.test_provider_response import event

pytestmark = pytest.mark.offline


def result(n, *, shelf=None, call_id=None, answer=None, usage=METER, **fields):
    if shelf is not None:
        fields["tool_calls"] = [
            {
                "type": "function",
                "id": call_id or f"call_{n}",
                "function": {"name": "lookup_shelf", "arguments": json.dumps({"index": shelf})},
            }
        ]
    row = event(
        NAME,
        answer,
        "tool_calls" if shelf is not None else "stop",
        stream=False,
        usage=usage,
        **fields,
    )
    row["id"] = f"response-{n}"
    return parse_response(OFF, [json.dumps(row).encode()], stream=False, elapsed_ns=50)


@pytest.mark.parametrize(
    "scenario,second,observed,answer",
    [
        ("ok", 8, "北窗", "南窗、北窗"),
        ("empty", 9, "[]", "南窗、无记录"),
        ("denied", 10, "无权", "南窗、无权"),
        ("failed", 11, "失败", "南窗、失败"),
    ],
)
def test_case_Q02_tool_calls_in_order_and_final_stop(scenario, second, observed, answer):
    from novel.gateway.probes import tools

    samples = result(1, shelf=7), result(2, shelf=second), result(3, answer=answer)
    sent = []
    for i, expected in enumerate(samples):
        request = tools.body(scenario, samples[:i])
        body = json.loads(request)
        assert body["tools"][0]["function"]["parameters"]["properties"]["index"]["enum"] == [
            7 if i == 0 else second
        ]
        assert body["model"] == NAME and not body["stream"] and body["max_tokens"] == 256
        assert body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in body
        assert len(body["tools"]) == 1 and body["tools"][0]["function"]["name"] == "lookup_shelf"
        assert body["tool_choice"] == (
            "none" if i == 2 else {"type": "function", "function": {"name": "lookup_shelf"}}
        )
        messages = body["messages"]
        assert [m["role"] for m in messages] == ["system", "user"] + ["assistant", "tool"] * i
        assert str(second) in messages[1]["content"] and "南窗" not in messages[1]["content"]
        if i:
            assert messages[:-2] == json.loads(sent[-1])["messages"]
            assert messages[-2]["tool_calls"] == list(samples[i - 1].reply.tool_calls)
            assert messages[-1] == {
                "role": "tool",
                "tool_call_id": f"call_{i}",
                "content": "南窗" if i == 1 else observed,
            }
        assert tools.validate(scenario, samples[:i], request, expected) is None
        sent.append(request)

    assert tools.verify(scenario, tuple(sent), samples) is None
    with pytest.raises(ValueError):
        tools.body(scenario, samples)
    with pytest.raises(ValueError):
        tools.verify(scenario, tuple(sent[:2]), samples[:2])
    with pytest.raises(ValueError):
        tools.validate(scenario, samples[:2], sent[2], result(3, answer="南窗、猜测"))
    with pytest.raises(ValueError):
        tools.validate(scenario, samples[:2], sent[2], result(3, shelf=7))


def test_case_Q02_never_forward_wrong_call_or_unverified_reply():
    from novel.gateway.probes import tools

    first, second = result(1, shelf=7), result(2, shelf=8)
    for bad in (
        second,
        result(1, shelf=7, reasoning_content="内部思考"),
        result(1, shelf=7, answer="已查"),
        result(1, shelf=7, usage=None),
    ):
        with pytest.raises(ValueError):
            tools.validate("ok", (), tools.body(), bad)
    before = tools.body("ok", (first,))
    for invalid in (
        result(2, shelf=7),
        result(2, shelf=10),
        result(2, answer="南窗"),
        result(1, shelf=8, call_id="new"),
        result(2, shelf=8, call_id="call_1"),
    ):
        with pytest.raises(ValueError):
            tools.validate("ok", (first,), before, invalid)
        with pytest.raises(ValueError):
            tools.body("ok", (first, invalid))

    final = tools.body("ok", (first, second))
    forged = json.loads(final)
    forged["messages"][-1]["tool_call_id"] = "call_1"
    for altered in (
        before,
        json.dumps(forged, ensure_ascii=False, separators=(",", ":")).encode(),
        final.replace("北窗".encode(), "改写".encode()),
    ):
        with pytest.raises(ValueError):
            tools.validate("ok", (first, second), altered, result(3, answer="南窗、北窗"))
    with pytest.raises(ValueError):
        tools.body("读另一部书")


def test_case_Q02_only_optional_zero_position_may_be_stripped():
    from novel.gateway.probes import tools

    first = result(1, shelf=7)
    first.reply.tool_calls[0]["index"] = 0
    outgoing = json.loads(tools.body("ok", (first,)))
    assert "index" not in outgoing["messages"][-2]["tool_calls"][0]
    first.reply.tool_calls[0]["index"] = 1
    with pytest.raises(ValueError):
        tools.body("ok", (first,))
