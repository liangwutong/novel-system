"""T04. Consume one provider response. Never retain the reasoning channel."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass

from novel.gateway.schema import Reply
from novel.prompts import Route
from novel.prompts.routes import FLASH, PRO, archived


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_tokens: int | None
    cache_write_tokens: int | None
    uncached_tokens: int | None
    reasoning_tokens: int | None


@dataclass(frozen=True, slots=True)
class Result:
    status: str
    reply: Reply | None
    request_id: str | None
    model: str | None
    usage: Usage | None
    elapsed_ns: int
    system_fingerprint: str | None = None


def _count(*values):
    """Overlapping provider aliases describe one quantity, never a sum."""
    count = None
    for value in values:
        if value is None:
            continue
        if type(value) is not int or value < 0 or (count is not None and count != value):
            raise ValueError
        count = value
    return count


def _usage(provider, raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError
    prompt = _count(raw.get("prompt_tokens"))
    output = _count(raw.get("completion_tokens"))
    if prompt is None or output is None:
        return None
    total = _count(raw.get("total_tokens"), prompt + output)
    inputs = raw.get("prompt_tokens_details")
    outputs = raw.get("completion_tokens_details")
    if inputs is None:
        inputs = {}
    if outputs is None:
        outputs = {}
    if not isinstance(inputs, dict) or not isinstance(outputs, dict):
        raise ValueError
    reasoning = _count(outputs.get("reasoning_tokens"))
    hit = _count(inputs.get("cached_tokens"))
    write = miss = None
    if provider == "deepseek":
        hit = _count(hit, raw.get("prompt_cache_hit_tokens"))
        miss = _count(raw.get("prompt_cache_miss_tokens"))
        if hit is not None and miss is not None and hit + miss != prompt:
            raise ValueError
    else:
        write = _count(inputs.get("cache_write_tokens"))
        if provider == "kimi":
            hit = _count(hit, raw.get("cached_tokens"))
        if provider == "qwen":
            write = _count(write, inputs.get("cache_creation_input_tokens"))
        if hit is not None and write is not None:
            miss = _count(prompt - hit - write)
    if any(n is not None and n > prompt for n in (hit, write, miss)):
        raise ValueError
    if reasoning is not None and reasoning > output:
        raise ValueError
    return Usage(prompt, output, total, hit, write, miss, reasoning)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _status(reply):
    if reply.refusal:
        return "refusal"
    if reply.finish_reason == "length":
        return "truncated"
    if reply.tool_calls or reply.finish_reason in ("tool_calls", "function_call"):
        return "mixed" if reply.content else "unexpected_tool"
    if not reply.finish_reason:
        return "missing_finish"
    if reply.finish_reason != "stop":
        return "unfinished"
    return "ok" if reply.content.strip() else "empty"


def parse_response(
    route: Route,
    frames: Iterable[bytes],
    *,
    stream: bool,
    elapsed_ns: int,
) -> Result:
    """Input units are complete SSE events or a single non-streaming JSON object."""
    if type(elapsed_ns) is not int or elapsed_ns < 0 or type(stream) is not bool:
        raise ValueError("invalid_transport_context")
    if route.provider == "google":
        from .gemini import parse_cloud

        return parse_cloud(route, frames, stream, elapsed_ns)
    request_id = model = finish = raw_usage = backend = None
    active = route.provider == "deepseek" and not archived()
    if active and route.model not in (FLASH, PRO):
        return Result("wrong_model", None, None, None, None, elapsed_ns)
    strict = active or route.model == FLASH
    unexpected_reasoning = False
    content = []
    tools = []
    refused = done = False

    def reject(code):
        return Result(code, None, request_id, model, None, elapsed_ns)

    try:
        for frame in frames:
            if not isinstance(frame, bytes) or done:
                return reject("invalid_response")
            if stream:
                frame = frame.strip()
                if not frame or frame.startswith(b":"):
                    continue
                if not frame.startswith(b"data:"):
                    return reject("invalid_response")
                frame = frame[5:].strip()
                if frame == b"[DONE]":
                    done = True
                    continue
            elif request_id is not None:
                return reject("invalid_response")

            row = json.loads(frame.decode(), object_pairs_hook=_unique)
            if not isinstance(row, dict):
                return reject("invalid_response")
            if row.get("error") is not None:
                return reject("provider_error")
            incoming, model = row.get("id"), row.get("model")
            if not all(isinstance(s, str) and s.strip() for s in (incoming, model)):
                return Result("invalid_response", None, None, None, None, elapsed_ns)
            if request_id is not None and incoming != request_id:
                return reject("wrong_request")
            request_id = incoming
            if model != route.model:
                return reject("wrong_model")

            if strict and (stamp := row.get("system_fingerprint")) is not None:
                if not (
                    isinstance(stamp, str)
                    and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", stamp)
                    and (backend is None or stamp == backend)
                ):
                    return reject("invalid_response")
                backend = stamp

            choices = row["choices"]
            if not isinstance(choices, list) or raw_usage is not None:
                return reject("invalid_response")
            raw_usage = row.get("usage")
            if not choices:
                # Kimi and Qwen emit an extra usage-only event after the stop.
                if not stream or route.provider == "deepseek" or not finish or raw_usage is None:
                    return reject("invalid_response")
                continue
            if len(choices) != 1 or finish is not None:
                return reject("invalid_response")
            choice = choices[0]
            if (
                not isinstance(choice, dict)
                or type(choice.get("index", 0)) is not int
                or choice.get("index", 0) != 0
            ):
                return reject("invalid_response")
            finish = choice.get("finish_reason")
            if finish is not None and not isinstance(finish, str):
                return reject("invalid_response")
            part = choice["delta" if stream else "message"]
            if not isinstance(part, dict) or part.get("role", "assistant") != "assistant":
                return reject("invalid_response")
            if strict and part.get("reasoning_content") is not None:
                if not isinstance(part["reasoning_content"], str):
                    return reject("invalid_response")
                unexpected_reasoning |= route.reasoning == "off" and bool(part["reasoning_content"])
            text = part.get("content")
            if active and stream and finish and (text or part.get("reasoning_content")):
                # DeepSeek emits the terminal reason and usage after the final text chunk.
                return reject("invalid_response")
            if text is not None:
                if not isinstance(text, str):
                    return reject("invalid_response")
                text.encode()
                content.append(text)
            refused |= bool(part.get("refusal")) or finish == "content_filter"
            calls = part.get("tool_calls")
            if calls is not None:
                if not isinstance(calls, list):
                    return reject("invalid_response")
                tools.extend(calls)
            if part.get("function_call") is not None:
                if strict:
                    return reject("invalid_response")
                tools.append(part["function_call"])
    except OSError:
        if not stream:
            return reject("interrupted")
        # Preserve only the visible prefix, never a completed reply.
        done = False
    except (ValueError, KeyError, RecursionError):
        return reject("invalid_response")

    if request_id is None:
        return reject("interrupted" if stream else "invalid_response")
    interrupted = stream and not done
    reason = "interrupted" if interrupted else (finish or "")
    reply = Reply("".join(content), reason, tool_calls=tuple(tools), refusal=refused)
    status = "interrupted" if interrupted else _status(reply)
    try:
        usage = _usage(route.provider, raw_usage)
        if active and usage is not None:
            if usage.completion_tokens > route.max_output or usage.total_tokens > route.window:
                raise ValueError
            if raw_usage.get("total_tokens") is None:
                usage = None
            elif status == "ok" and (usage.cached_tokens is None or usage.uncached_tokens is None):
                # Incomplete usage is retained for reconciliation, never priced as a free input.
                status = "missing_usage"
    except ValueError:
        return Result("invalid_usage", reply, request_id, model, None, elapsed_ns, backend)
    if status == "ok" and usage is None:
        status = "missing_usage"
    if unexpected_reasoning or (
        strict and route.reasoning == "off" and usage and usage.reasoning_tokens
    ):
        return Result("unexpected_reasoning", None, request_id, model, usage, elapsed_ns, backend)
    return Result(status, reply, request_id, model, usage, elapsed_ns, backend)
