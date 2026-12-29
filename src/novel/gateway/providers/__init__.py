"""T04. Build only the bytes for a selected profile. No credential or I/O capability."""

import json
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING

from novel.gateway.probes import seam
from novel.prompts import RoundKey, Route
from novel.prompts.compile import Compiled, CompileError
from novel.prompts.compile.model import canonical
from novel.prompts.compile.render import deepseek_body, recount
from novel.prompts.routes import FLASH, allows, archived, streaming

if TYPE_CHECKING:
    from novel.bootstrap.config import GatewayConfig

_CONTEXT = set(
    "snapshot materials permission prerequisites budget retry purpose receiver viewpoint template cutoff moment tools contract".split()
)
_LOCATION = set("schema card mode revision parent chapter scene branch step attempt".split())


@dataclass(frozen=True, slots=True)
class Frozen:
    data: bytes = field(repr=False)

    @property
    def fingerprint(self):
        return sha256(self.data).hexdigest()


@dataclass(frozen=True, slots=True)
class Wire:
    key: RoundKey
    route: Route
    url: str
    stream: bool
    input_bound: int
    body: bytes = field(repr=False)

    def verify_body(self, candidate: bytes) -> None:
        """Compare the final body with the locally compiled whitelist, including order."""
        if type(candidate) is not bytes or candidate != self.body:
            raise ValueError("body_changed")

    def freeze(self, locator: dict, context: dict, marks=()) -> Frozen:
        if (
            locator.keys() != _LOCATION
            or any(
                type(locator[k]) is not int or locator[k] < 1
                for k in ("schema", "revision", "step", "attempt")
            )
            or locator["schema"] != 1
            or locator["card"] != self.key.card
            or locator["mode"] != self.key.mode
            or locator["revision"] != self.key.revision
        ):
            raise ValueError("locator")
        if type(context) is not dict or not _CONTEXT <= context.keys():
            raise ValueError("context")
        return Frozen(
            canonical(
                {
                    "locator": locator,
                    "context": context,
                    "body": self.body.decode(),
                    "body_sha256": sha256(self.body).hexdigest(),
                    "marks": marks,
                }
            ).encode()
        )


def _params(route: Route, stream: bool):
    params = {}
    if route.provider == "qwen":
        params["enable_thinking"] = route.reasoning != "off"
    elif route.model == FLASH:
        if not (
            route.provider == "deepseek"
            and route.reasoning in ("off", "low", "high", "max")
            and type(route.max_output) is int
            and 1 <= route.max_output <= 393216
            and type(route.window) is int
            and route.max_output < route.window <= 1048576
            and route.format in ("text", "json_object")
        ):
            raise ValueError("flash_profile")
        thinking = route.reasoning != "off"
        params["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if not thinking and route.format == "text":
            params["temperature"] = 1.0
    elif route.provider == "deepseek":
        params["thinking"] = {"type": "enabled"}
    elif route.provider != "kimi":
        raise ValueError("provider")
    if route.reasoning != "off":
        params["reasoning_effort"] = route.reasoning
    params["max_tokens" if route.provider == "deepseek" else "max_completion_tokens"] = (
        route.max_output
    )
    params["stream"] = stream
    if stream and route.provider != "deepseek":
        params["stream_options"] = {"include_usage": True}
    return params


def matches_messages(wire: Wire, compiled: Compiled) -> bool:
    """Compare the model-visible envelope with the approved messages, including G11."""
    if wire.route.provider == "google":
        from .gemini import payload

        return wire.route == compiled.template.route and wire.body == payload(compiled)
    if wire.route.provider == "deepseek" and not archived():
        return (
            wire.route == compiled.template.route
            and wire.key == compiled.template.key
            and wire.stream is streaming(wire.key)
            and wire.url == "https://api.deepseek.com/chat/completions"
            and wire.body
            == deepseek_body(wire.key, wire.route, compiled.system, compiled.user).encode()
        )
    return json.loads(wire.body).get("messages") == [
        {"role": "system", "content": compiled.system},
        {"role": "user", "content": compiled.user},
    ]


def compile_request(config: "GatewayConfig", compiled: Compiled, *, stream: bool) -> Wire:
    if type(stream) is not bool:
        raise ValueError("stream")
    key = compiled.template.key
    route = compiled.template.route
    if (
        not (allows(key, route) or archived() and stream and seam.is_cut(compiled))
        or route.provider != compiled.receiver.provider
    ):
        raise ValueError("route")
    endpoint = next((e for e in config.endpoints if e.provider == route.provider), None)
    if endpoint is None:
        raise ValueError("missing_endpoint")
    if bool(compiled.output_format) != (route.format != "text"):
        raise ValueError("format")
    if route.provider == "google":
        from .gemini import compile_cloud

        return compile_cloud(endpoint.base_url, compiled, stream)
    active = route.provider == "deepseek" and not archived()
    if active or route.model == FLASH:
        if endpoint.base_url != "https://api.deepseek.com":
            raise ValueError("deepseek_endpoint" if active else "flash_endpoint")
        # T02 has already counted the T03 example. Do not append unapproved instructions.
        if compiled.output_format and not (
            "json" in compiled.template.object_clause.lower()
            and compiled.system.endswith(
                "\n" + compiled.template.object_clause + "\n" + compiled.output_format
            )
            and isinstance(shape := json.loads(compiled.output_format), dict)
            and isinstance(shape.get("示例"), dict)
        ):
            raise ValueError("format")
    if active:
        if stream is not streaming(key):
            raise ValueError("deepseek_stream")
        raw = deepseek_body(key, route, compiled.system, compiled.user).encode()
        usage = compiled.usage
        bound = max(len(raw), usage.input_tokens)
        capacity = min(usage.window, route.window) - route.max_output - usage.margin
        if bound > capacity:
            # Check the actual serialized body independently. Keep bound unchanged for billing.
            counted = recount(raw.decode())
            if counted is None or counted[0] > usage.input_tokens or usage.input_tokens > capacity:
                raise CompileError("split_required", usage)
        return Wire(key, route, endpoint.base_url + "/chat/completions", stream, bound, raw)
    params = _params(route, stream)
    # T02 counts messages and output format. Bound just the extra top-level fields by bytes.
    extra = len(canonical({"model": route.model, **params}).encode()) - 1
    usage = compiled.usage
    bound = usage.input_tokens + extra
    if bound + route.max_output + usage.margin > min(usage.window, route.window):
        raise CompileError("split_required", usage)
    body = {
        "model": route.model,
        "messages": [
            {"role": "system", "content": compiled.system},
            {"role": "user", "content": compiled.user},
        ],
        **params,
    }
    if compiled.output_format:
        fmt = {"type": route.format}
        if route.format == "json_schema":
            fmt["json_schema"] = json.loads(compiled.output_format)
        body["response_format"] = fmt
    # Never canonicalize the ordered service schema as a side effect of replay.
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return Wire(key, route, endpoint.base_url + "/chat/completions", stream, bound, raw)
