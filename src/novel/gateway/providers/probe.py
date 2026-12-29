"""Fixed, non-streaming Flash tool probe. No generic execution or external input."""

import json
import re

from novel.prompts.routes import FLASH

from .response import Result, _unique

_NAME = "lookup_shelf"
_LOCATION = "南窗"


def _call(first, *, index=7):
    reply = first.reply
    if not (
        first.model == FLASH
        and first.status == "unexpected_tool"
        and first.request_id
        and first.usage
        and not first.usage.reasoning_tokens
        and reply
        and reply.finish_reason == "tool_calls"
        and not reply.content
        and len(reply.tool_calls) == 1
    ):
        raise ValueError("tool_probe")
    call = reply.tool_calls[0]
    if isinstance(call, dict) and type(call.get("index")) is int and call["index"] == 0:
        call = {k: v for k, v in call.items() if k != "index"}
    if not (
        isinstance(call, dict)
        and call.keys() == {"id", "type", "function"}
        and isinstance(call["id"], str)
        and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", call["id"])
        and call["type"] == "function"
        and isinstance(f := call["function"], dict)
        and f.keys() == {"name", "arguments"}
        and f["name"] == _NAME
        and isinstance(f["arguments"], str)
    ):
        raise ValueError("tool_probe")
    try:
        args = json.loads(f["arguments"], object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("tool_probe") from None
    if args != {"index": index} or type(args["index"]) is not int:
        raise ValueError("tool_probe")
    return call


def tool_body(previous: Result | None = None) -> bytes:
    """Compile only a synthetic first turn or its validated same-ID reply."""
    messages = [
        {"role": "system", "content": "只查一次货架，拿到结果后只回复地点原文。"},
        {"role": "user", "content": "请查编号为7的货架在哪里。"},
    ]
    choice = {"type": "function", "function": {"name": _NAME}}
    if previous is not None:
        call = _call(previous)
        messages.extend(
            (
                {"role": "assistant", "content": None, "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call["id"], "content": _LOCATION},
            )
        )
        choice = "none"
    params = {
        "type": "object",
        "properties": {"index": {"type": "integer", "enum": [7]}},
        "required": ["index"],
        "additionalProperties": False,
    }
    data = {
        "model": FLASH,
        "messages": messages,
        "thinking": {"type": "disabled"},
        "max_tokens": 256,
        "stream": False,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": _NAME,
                    "description": "按货架编号查地点。",
                    "parameters": params,
                },
            }
        ],
        "tool_choice": choice,
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def verify_tool(first: Result, second: Result) -> None:
    """The probe runner separately binds both sends to the exact signed request bytes."""
    _call(first)
    if not (
        second.status == "ok"
        and second.model == first.model
        and second.request_id
        and second.request_id != first.request_id
        and second.usage
        and not second.usage.reasoning_tokens
        and second.reply
        and second.reply.content == _LOCATION
    ):
        raise ValueError("tool_probe")
