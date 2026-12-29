"""Native Google Cloud v1 text profile. Pure codecs, no HTTP, credentials or retry."""

import json
import re

from novel.gateway.schema import Reply
from novel.prompts.compile import CompileError
from novel.prompts.compile.render import cloud_body
from novel.prompts.routes import ARGON, CARBON, streaming

from .response import Result, Usage, _unique

_BASE = re.compile(
    r"https://aiplatform\.googleapis\.com/v1/projects/[a-z][a-z0-9-]{4,28}[a-z0-9]"
    r"/locations/global/publishers/google/models"
)
_MODELS = (ARGON, CARBON)
_BLOCKED = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "MODEL_ARMOR",
    "IMAGE_SAFETY",
}


def valid_endpoint(url):
    return type(url) is str and _BASE.fullmatch(url) is not None


def url(base, model, stream):
    if not valid_endpoint(base) or model not in _MODELS:
        raise ValueError("google_endpoint")
    return f"{base}/{model}:" + ("streamGenerateContent?alt=sse" if stream else "generateContent")


def compile_cloud(endpoint, compiled, stream):
    from . import Wire

    route = compiled.template.route
    if stream is not streaming(compiled.template.key):
        raise ValueError("google_stream")
    target = url(endpoint, route.model, stream)
    if not (
        route.provider == "google"
        and compiled.receiver.region == "global"
        and route.reasoning in ("low", "medium", "high")
        and route.format in ("text", "json_schema")
        and type(route.max_output) is int
        and 1 <= route.max_output <= (65536 if stream else 32768)
        and type(route.window) is int
        and route.max_output < route.window <= 1048576
    ):
        raise ValueError("google_profile")
    body = payload(compiled)
    usage = compiled.usage
    # Count the exact cloud envelope too. No network token estimator in replay.
    bound = max(usage.input_tokens, len(body))
    if bound + usage.margin + route.max_output > min(usage.window, route.window):
        raise CompileError("split_required", usage)
    return Wire(compiled.template.key, route, target, stream, bound, body)


def payload(compiled):
    shape = json.loads(compiled.output_format) if compiled.output_format else None
    if compiled.output_format and (
        not isinstance(shape, dict) or shape.get("type") != "OBJECT" or not shape.get("properties")
    ):
        raise ValueError("google_schema")
    return cloud_body(compiled.template.route, compiled.system, compiled.user, shape).encode()


def _usage(data):
    if data is None:
        return None
    if type(data) is not dict:
        raise ValueError

    def count(name, default=None):
        value = data.get(name, default)
        if type(value) is not int or value < 0:
            raise ValueError
        return value

    prompt = count("promptTokenCount")
    hit = count("cachedContentTokenCount", 0)
    thoughts = count("thoughtsTokenCount", 0)
    visible = count("candidatesTokenCount", 0)
    total = count("totalTokenCount")
    # B03 is application-managed. A provider tool exchange is outside this contract.
    if (
        not prompt
        or hit > prompt
        or count("toolUsePromptTokenCount", 0)
        or total != prompt + visible + thoughts
    ):
        raise ValueError
    return Usage(prompt, visible + thoughts, total, hit, None, prompt - hit, thoughts)


def parse_cloud(route, frames, stream, elapsed):
    """One candidate. Only terminal counters can settle a request. No OpenAI sentinel."""
    ident = model = finish = metadata = None
    content = []
    blocked = False
    unexpected_tool = False

    def fail(status):
        prefix = None
        if (
            status == "interrupted"
            and stream
            and route.format == "text"
            and content
            and not blocked
            and not unexpected_tool
        ):
            prefix = Reply("".join(content), "interrupted")
        return Result(status, prefix, ident, model, None, elapsed)

    try:
        for frame in frames:
            if not isinstance(frame, bytes):
                return fail("invalid_response")
            if stream:
                frame = frame.strip()
                if not frame or frame.startswith(b":"):
                    continue
                if not frame.startswith(b"data:"):
                    return fail("invalid_response")
                frame = frame[5:].strip()
            elif ident is not None:
                return fail("invalid_response")
            row = json.loads(frame.decode(), object_pairs_hook=_unique)
            if not isinstance(row, dict):
                return fail("invalid_response")
            if "error" in row:
                return fail("provider_error")
            version = row.get("modelVersion")
            if version != route.model or version not in _MODELS:
                if version in _MODELS:
                    model = version
                return fail("wrong_model")
            model = version
            current = row.get("responseId")
            if type(current) is not str or not current.strip():
                return fail("invalid_response")
            if ident is not None and current != ident:
                return fail("wrong_request")
            ident = current
            candidates = row.get("candidates", [])
            if not isinstance(candidates, list) or len(candidates) > 1:
                return fail("invalid_response")
            feedback = row.get("promptFeedback") or {}
            if not isinstance(feedback, dict):
                return fail("invalid_response")
            if feedback.get("blockReason"):
                blocked = True
            # Intermediate events may contain cumulative or partial usage. Never add
            # them or settle from an old fragment if the last chunk loses its meter.
            if finish is not None:
                if candidates or metadata is not None or "usageMetadata" not in row:
                    return fail("invalid_response")
                metadata = row["usageMetadata"]
                continue
            if not candidates:
                if blocked:
                    metadata = row.get("usageMetadata")
                    finish = "SAFETY"
                    continue
                return fail("invalid_response")
            item = candidates[0]
            if (
                type(item) is not dict
                or type(item.get("index", 0)) is not int
                or item.get("index", 0) != 0
            ):
                return fail("invalid_response")
            body = item.get("content", {})
            if not isinstance(body, dict) or body.get("role", "model") != "model":
                return fail("invalid_response")
            parts = body.get("parts", [])
            if not isinstance(parts, list):
                return fail("invalid_response")
            for part in parts:
                if not isinstance(part, dict) or type(part.get("thought", False)) is not bool:
                    return fail("invalid_response")
                if "functionCall" in part or "functionResponse" in part:
                    unexpected_tool = True
                    continue
                if part.keys() - {"text", "thought", "thoughtSignature"}:
                    return fail("invalid_response")
                if part.get("thought") is True or (
                    "text" not in part and "thoughtSignature" in part
                ):
                    continue
                text = part["text"]
                if type(text) is not str:
                    return fail("invalid_response")
                text.encode()
                content.append(text)
            finish = item.get("finishReason")
            if finish is not None and type(finish) is not str:
                return fail("invalid_response")
            if finish:
                blocked |= finish in _BLOCKED
                metadata = row.get("usageMetadata")
    except (ValueError, KeyError, RecursionError):
        return fail("invalid_response")
    except OSError:
        return fail("interrupted")
    if not finish:
        return fail("interrupted" if stream else "missing_finish")
    try:
        usage = _usage(metadata)
    except ValueError:
        return fail("invalid_usage")
    if usage and usage.completion_tokens > route.max_output:
        return fail("invalid_usage")
    reply = None
    if blocked:
        status = "refusal"
    elif unexpected_tool:
        status = "unexpected_tool"
    elif finish == "MAX_TOKENS":
        status = "truncated"
        if route.format == "text" and content:
            reply = Reply("".join(content), "length")
    elif finish != "STOP":
        status = "unfinished"
    elif not usage:
        status = "missing_usage"
    elif not "".join(content).strip():
        status = "empty"
    elif usage.completion_tokens == usage.reasoning_tokens:
        return fail("invalid_usage")
    else:
        reply = Reply("".join(content), "stop")
        status = "ok"
    return Result(status, reply, ident, model, usage, elapsed)
