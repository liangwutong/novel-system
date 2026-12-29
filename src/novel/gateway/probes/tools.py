"""Q02. Two finite, read-only simulated lookups. Never send or persist a request."""

import json

from novel.gateway.providers.probe import _call, tool_body
from novel.gateway.providers.response import Result
from novel.prompts.routes import FLASH

# Second shelf, tool result, expected rendering. No general-purpose lookup is exposed.
_CASES = {
    "ok": (8, "北窗", "北窗"),
    "empty": (9, "[]", "无记录"),
    "denied": (10, "无权", "无权"),
    "failed": (11, "失败", "失败"),
}
SCENARIOS = tuple(_CASES)


def _history(scenario, results):
    if type(scenario) is not str or scenario not in _CASES:
        raise ValueError("tool_scenario")
    shelf, returned, expected = _CASES[scenario]
    messages = [
        {
            "role": "system",
            "content": (
                "按用户顺序逐一查货架，每次只查一个编号，拿到上一个结果后才能查下一个。"
                "只查指定的两次。结果为[]时记作无记录，遇到无权或失败原样记录并停止，不重试、不猜测。"
                "查完只输出两个结果，用顿号分隔，不加其他文字。"
            ),
        },
        {"role": "user", "content": f"请先查7号货架，再查{shelf}号货架，按顺序告诉我位置。"},
    ]
    seen = set()
    call_ids = set()
    for n, result in enumerate(results):
        if (
            type(result) is not Result
            or not result.request_id
            or result.request_id in seen
            or result.model != FLASH
            or not result.usage
            or result.usage.reasoning_tokens
            or result.usage.cached_tokens is None
            or result.usage.uncached_tokens is None
        ):
            raise ValueError("tool_evidence")
        seen.add(result.request_id)
        if n == 2:
            if not (
                result.status == "ok"
                and result.reply
                and result.reply.content == "南窗、" + expected
            ):
                raise ValueError("tool_stop")
            break
        call = _call(result, index=7 if n == 0 else shelf)
        if call["id"] in call_ids:
            raise ValueError("tool_pair")
        call_ids.add(call["id"])
        messages.extend(
            (
                {"role": "assistant", "content": None, "tool_calls": [call]},
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": "南窗" if n == 0 else returned,
                },
            )
        )
    return messages


def body(scenario: str = "ok", previous: tuple[Result, ...] = ()) -> bytes:
    """Only selected replies of this same probe may be supplied by the gateway."""
    if type(previous) is not tuple or len(previous) > 2:
        raise ValueError("tool_turn")
    data = json.loads(tool_body())
    data["messages"] = _history(scenario, previous)
    data["tools"][0]["function"]["parameters"]["properties"]["index"]["enum"] = [
        7 if not previous else _CASES[scenario][0],
    ]
    if len(previous) == 2:
        data["tool_choice"] = "none"
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def validate(scenario: str, previous: tuple[Result, ...], sent: bytes, result: Result) -> None:
    """Check one exact physical request and its decoded response before the receipt."""
    if type(sent) is not bytes or sent != body(scenario, previous):
        raise ValueError("tool_body")
    _history(scenario, (*previous, result))


def verify(scenario: str, bodies: tuple[bytes, ...], results: tuple[Result, ...]) -> None:
    if len(bodies) != 3 or len(results) != 3:
        raise ValueError("tool_turn")
    for i, result in enumerate(results):
        validate(scenario, results[:i], bodies[i], result)
