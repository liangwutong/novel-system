"""T04 real frame boundaries and synthetic token accounting. No network."""

import json
from pathlib import Path

import pytest

from novel.gateway.schema import Reply
from novel.prompts import RoundKey, load_registry

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]
COUNTS = {"prompt_tokens": 90, "completion_tokens": 18, "total_tokens": 108}
DONE = b"data: [DONE]\n\n"


@pytest.fixture
def parse():
    from novel.gateway.providers.response import parse_response

    return parse_response


def route(card):
    return load_registry().rounds[RoundKey(card)].route


def event(model, text=None, reason=None, *, stream=True, usage=None, **fields):
    msg = {"content": text, **fields}
    choice = {"index": 0, "delta" if stream else "message": msg, "finish_reason": reason}
    return {"id": "resp-1", "model": model, "choices": [choice], "usage": usage}


def sse(item):
    return b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\r\n\r\n"


def test_case_T04_registered_T09_frames_are_readable(parse):
    path = Path(__file__).parent / "fixtures/T09/two-questions.v1.json"
    for e in json.loads(path.read_bytes())["events"]:
        writing = e["name"] == "writing"
        route_ = route(e["request"]["locator"]["card"])
        frames = (raw.encode() for raw in e["frames"])
        result = parse(route_, frames, stream=writing, elapsed_ns=57)
        assert result.status == "ok" and result.elapsed_ns == 57
        assert result.request_id == "c-" + e["name"] and result.model == route_.model
        assert result.usage.prompt_tokens == 260 and result.usage.completion_tokens == 60
        assert result.usage.cached_tokens is result.usage.reasoning_tokens is None
        if writing:
            assert result.reply == Reply("沈禾没松手。", "stop")
        else:
            assert json.loads(result.reply.content)["决定"] == "退回任务"


@pytest.mark.parametrize("card", ["W04", "I01", "V02"])
def test_case_T04_stream_end_and_billing_units(parse, card):
    target = route(card)
    model = target.model
    usage = {**COUNTS, "completion_tokens_details": {"reasoning_tokens": 11}}
    rows = [
        b": keep-alive\n\n",
        sse(event(model, reasoning_content="不可保存的内部文本")),
        sse(event(model, " 他说：\r\n")),
        sse(event(model, "“我去查。” ")),
    ]
    end = event(model, "", "stop")
    detail = {"cached_tokens": 20}
    if target.provider == "deepseek":
        usage.update(prompt_cache_hit_tokens=20, prompt_cache_miss_tokens=70)
        rows.append(sse(dict(end, usage={**usage, "prompt_tokens_details": detail})))
    else:
        detail["cache_write_tokens"] = 30
        if target.provider == "qwen":
            detail["cache_creation_input_tokens"] = 30
        rows.extend(
            (sse(end), sse(dict(end, choices=[], usage={**usage, "prompt_tokens_details": detail})))
        )
    rows.append(DONE)
    result = parse(target, iter(rows), stream=True, elapsed_ns=180)
    assert result.status == "ok"
    assert result.reply == Reply(" 他说：\r\n“我去查。” ", "stop")
    assert "不可保存" not in repr(result)
    meter = result.usage
    assert meter.prompt_tokens == 90 and meter.completion_tokens == 18 and meter.total_tokens == 108
    assert meter.reasoning_tokens == 11 and meter.cached_tokens == 20
    assert meter.cache_write_tokens == (None if card == "V02" else 30)
    assert meter.uncached_tokens == (70 if card == "V02" else 40)


def test_case_T04_truncation_disconnect_and_metadata_are_distinct(parse):
    target = route("W04")
    model = target.model
    piece = sse(event(model, "半句"))
    end = event(model, "", "stop")
    meter = sse(dict(end, choices=[], usage=COUNTS))

    def status(*rows):
        return parse(target, rows, stream=True, elapsed_ns=0).status

    assert status(piece, sse(end), meter) == "interrupted"
    assert status(piece, sse(end), DONE) == "missing_usage"
    assert status(piece, DONE) == "missing_finish"
    assert status(sse(end), meter, DONE) == "empty"
    assert status(piece, sse(event(model, "", "length")), meter, DONE) == "truncated"
    assert status(piece, sse(dict(end, model="other")), meter, DONE) == "wrong_model"
    assert status(piece, sse(dict(end, id="other")), meter, DONE) == "wrong_request"
    assert status(piece, sse(end), meter, meter, DONE) == "invalid_response"
    assert status(piece, sse(end), meter, DONE, piece) == "invalid_response"
    assert status(sse({"error": {"code": "server_error"}})) == "provider_error"


def test_case_T04_nonstream_rejects_mixed_events_and_bad_usage(parse):
    target = route("V02")

    def receive(text="{}", reason="stop", usage=COUNTS, **fields):
        item = event(target.model, text, reason, stream=False, usage=usage, **fields)
        return parse(target, [json.dumps(item).encode()], stream=False, elapsed_ns=1)

    assert receive("  ").status == "empty"
    assert receive(None, "content_filter").status == "refusal"
    assert receive(reason="aborted").status == "unfinished"
    tools = [{"id": "t", "type": "function", "function": {"name": "call", "arguments": "{}"}}]
    mixed = receive(tool_calls=tools)
    assert mixed.status == "mixed" and mixed.reply.tool_calls
    assert receive(None, "tool_calls", tool_calls=tools).status == "unexpected_tool"
    assert receive(usage=None).status == "missing_usage"
    for change in (
        {"total_tokens": 107},
        {"completion_tokens": False},
        {"prompt_tokens": -2},
        {"completion_tokens_details": {"reasoning_tokens": 19}},
        {"prompt_cache_hit_tokens": 9, "prompt_cache_miss_tokens": 80},
        {"prompt_cache_hit_tokens": 9, "prompt_tokens_details": {"cached_tokens": 7}},
    ):
        assert receive(usage=COUNTS | change).status == "invalid_usage"
    assert receive(reasoning_content="private").reply == Reply("{}", "stop")


def test_case_T04_partial_disconnect_is_preserved_without_a_success(parse):
    target = route("W04")

    def frames():
        yield sse(event(target.model, "他刚", reasoning_content="隐藏内容"))
        raise ConnectionError

    result = parse(target, frames(), stream=True, elapsed_ns=80)
    assert result.status == "interrupted"
    assert result.reply == Reply("他刚", "interrupted")
    assert result.usage is None and "隐藏内容" not in repr(result)


def test_case_T04_partial_cache_and_null_details_are_unknown(parse):
    target = route("W04")
    usage = COUNTS | {
        "completion_tokens_details": None,
        "prompt_tokens_details": {"cache_write_tokens": 9},
    }
    row = event(target.model, "续", "stop", stream=False, usage=usage)
    result = parse(target, [json.dumps(row).encode()], stream=False, elapsed_ns=9)
    assert result.status == "ok" and result.usage.cache_write_tokens == 9
    assert (
        result.usage.cached_tokens
        is result.usage.uncached_tokens
        is result.usage.reasoning_tokens
        is None
    )


def test_case_T04_choice_index_is_an_integer(parse):
    target = route("W04")
    row = event(target.model, "一句", "stop", stream=False, usage=COUNTS)
    for wrong in (False, 0.0):
        row["choices"][0]["index"] = wrong
        result = parse(target, [json.dumps(row).encode()], stream=False, elapsed_ns=1)
        assert result.status == "invalid_response"
