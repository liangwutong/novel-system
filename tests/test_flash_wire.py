"""T04. Hand-authored Flash request and response vectors. No endpoint calls."""

import json
from dataclasses import replace

import pytest

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.providers import compile_request
from novel.gateway.providers.response import parse_response
from novel.gateway.schema import Reply, ReplySchema
from novel.prompts import RoundKey, Route, load_registry
from novel.prompts.compile import Block, compile_prompt
from tests.test_provider_requests import Finding
from tests.test_provider_requests import endpoints as endpoints
from tests.test_provider_response import DONE, event, sse

pytestmark = pytest.mark.offline
NAME = "deepseek-flash"
METER = {
    "prompt_tokens": 70,
    "completion_tokens": 6,
    "total_tokens": 76,
    "prompt_cache_hit_tokens": 64,
    "prompt_cache_miss_tokens": 6,
    "prompt_tokens_details": {"cached_tokens": 64},
}
OFF = Route("deepseek", NAME, "off", 256, 32000, "text")


def request(card, *, thinking=None):
    from novel.prompts.routes import flash

    key = RoundKey(card)
    route = flash(key, thinking=thinking)
    model = ReplySchema(key, None if card == "W04" else Finding, route=route)
    blocks = tuple(
        Block(s, "书架有七层。", RecordRef("本书", "场景", i, 1))
        for i, s in enumerate(load_registry().rounds[key].required, 1)
    )
    compiled = compile_prompt(
        Request("本书", "标识", 1, "首案", Versions("本书", "快照", 1, 0, 1, 1, 1, 1, 1), {}),
        key,
        blocks,
        receiver=Receiver(card, "deepseek", "cn", 0, False, False),
        purpose="核对",
        cutoff=0,
        moment=0,
        output_format=model.output_format,
        route=route,
    )
    return compiled


def test_case_T04_flash_wire_exact_off_and_json(endpoints):
    for card in ("W04", "P07"):
        compiled = request(card)
        text = card == "W04"
        wire = compile_request(endpoints, compiled, stream=text)
        assert wire.url == "https://api.deepseek.com/chat/completions"
        expected = {
            "model": NAME,
            "messages": [
                {"role": "system", "content": compiled.system},
                {"role": "user", "content": compiled.user},
            ],
            "thinking": {"type": "disabled" if text else "enabled"},
        }
        if text:
            expected["temperature"] = 1.0
        else:
            assert "json" in compiled.system.lower()
            assert json.loads(compiled.output_format)["示例"] == {"证词": "证词", "人物": "人物"}
            expected["reasoning_effort"] = compiled.template.route.reasoning
        expected.update(max_tokens=compiled.template.route.max_output, stream=text)
        if not text:
            expected["response_format"] = {"type": "json_object"}
        assert wire.body == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()
        assert (
            wire.input_bound + wire.route.max_output + compiled.usage.margin
            <= compiled.usage.window
        )

    for invalid in (
        replace(compiled, system="遗漏说明"),
        replace(compiled, output_format='{"type":"object"}'),
    ):
        with pytest.raises(ValueError):
            compile_request(endpoints, invalid, stream=False)
    for options in ({"max_output": 393217}, {"window": 1048577}, {"reasoning": "unsupported"}):
        route = replace(compiled.template.route, **options)
        altered = replace(compiled, template=replace(compiled.template, route=route))
        with pytest.raises(ValueError):
            compile_request(endpoints, altered, stream=False)
    rogue = replace(
        endpoints,
        endpoints=(
            replace(endpoints.endpoints[-1], provider="deepseek", base_url="https://example.org"),
        ),
    )
    with pytest.raises(ValueError):
        compile_request(rogue, compiled, stream=False)


def test_case_T04_flash_writer_trial_keeps_same_messages(endpoints):
    normal = compile_request(endpoints, request("W04"), stream=True)
    thinking = compile_request(endpoints, request("W04", thinking=True), stream=True)
    body = json.loads(thinking.body)
    assert body["messages"] == json.loads(normal.body)["messages"]
    assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "high"
    assert not body.keys() & {"temperature", "top_p", "tools", "stream_options", "response_format"}


def test_case_T04_flash_sse_last_choice_and_backend_stamp():
    def receive(*rows):
        return parse_response(replace(OFF, reasoning="high"), rows, stream=True, elapsed_ns=42)

    def piece(*args, **kwargs):
        return sse(dict(event(NAME, *args, **kwargs), system_fingerprint="fp_01"))

    first = piece(reasoning_content="不得入库")
    last = piece("", "stop", usage=METER | {"completion_tokens_details": {"reasoning_tokens": 3}})
    rows = (b": keep-alive\n\n", first, piece("春"), piece("雨"), last)
    result = receive(*rows, DONE)
    assert result.status == "ok" and result.system_fingerprint == "fp_01"
    assert result.reply == Reply("春雨", "stop")
    assert (
        result.usage.cached_tokens,
        result.usage.uncached_tokens,
        result.usage.reasoning_tokens,
    ) == (64, 6, 3)
    assert receive(*rows).status == "interrupted"
    assert receive(first, piece("上", "length", usage=METER), DONE).status == "truncated"
    for bad in ("fp_02", "bad\nline", "x" * 129, 9):
        frame = sse(dict(event(NAME, "春雨", "stop", usage=METER), system_fingerprint=bad))
        assert receive(first, frame, DONE).status == "invalid_response"
    assert receive(first, piece(" ", "stop", usage=METER), DONE).status == "empty"
    assert "不得入库" not in repr(result)


def single(content, reason="stop", *, rid="resp-1", **kwargs):
    row = event(NAME, content, reason, stream=False, usage=METER, **kwargs)
    row["id"] = rid
    return parse_response(OFF, [json.dumps(row).encode()], stream=False, elapsed_ns=60)


def test_case_T04_flash_refuses_thinking_drift_and_legacy_tool():
    answer = single("春雨", reasoning_content="不得传递")
    assert answer.status == "unexpected_reasoning" and answer.reply is None
    assert answer.usage.total_tokens == 76 and "不得传递" not in repr(answer)
    legacy = single(
        None, "tool_calls", function_call={"type": "function", "id": "x", "function": {}}
    )
    assert legacy.status == "invalid_response"


def test_case_T04_flash_native_non_thinking_probe():
    from novel.gateway.providers.probe import tool_body, verify_tool

    start = json.loads(tool_body())
    assert start["model"] == NAME and start["thinking"] == {"type": "disabled"}
    assert start["max_tokens"] == 256 and start["stream"] is False
    assert start["tool_choice"] == {"type": "function", "function": {"name": "lookup_shelf"}}
    assert len(start["tools"]) == 1 and start["tools"][0]["function"]["name"] == "lookup_shelf"
    f = {"name": "lookup_shelf", "arguments": '{"index": 7}'}
    call = {"id": "call_A-7", "type": "function", "function": f}
    first = single(None, "tool_calls", tool_calls=[call])
    assert first.status == "unexpected_tool"
    next_body = json.loads(tool_body(first))
    assert next_body["tool_choice"] == "none"
    assert next_body["messages"][:2] == start["messages"]
    assistant, tool = next_body["messages"][2:]
    assert assistant["role"] == "assistant" and assistant["tool_calls"] == [call]
    assert "reasoning_content" not in assistant
    assert tool == {"role": "tool", "tool_call_id": "call_A-7", "content": "南窗"}
    final = single("南窗", rid="resp-2")
    assert verify_tool(first, final) is None

    for invalid in (
        first,
        single("南窗"),
        single("东窗", rid="resp-2"),
        single("南窗", "length", rid="resp-2"),
    ):
        with pytest.raises(ValueError):
            verify_tool(first, invalid)
    for calls in (
        [call, call],
        [call | {"id": ""}],
        [call | {"type": "other"}],
        [call | {"function": f | {"name": "other"}}],
        *(
            [call | {"function": f | {"arguments": args}}]
            for args in (
                '{"index":8}',
                '{"index":7.0}',
                '{"index":7,"x":0}',
                '{"index":8,"index":7}',
                "broken",
            )
        ),
    ):
        with pytest.raises(ValueError):
            tool_body(single(None, "tool_calls", tool_calls=calls))
    for bad in (
        single("多余", "tool_calls", tool_calls=[call]),
        single(None, "tool_calls", tool_calls=[call], reasoning_content="不得回传"),
    ):
        with pytest.raises(ValueError):
            tool_body(bad)
