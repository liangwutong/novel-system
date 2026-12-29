"""Two-message rendering and input accounting at the receiving model."""

import json
import re
from contextvars import ContextVar

from novel.core.material import Citation, Domain
from novel.prompts.routes import FLASH, PRO, archived, streaming

from .model import CompileError, Usage, canonical, require

# Enabled only for sessions with the pinned local V4 tokenizer.
_v4_counter = ContextVar("v4_counter", default=None)


def recount(serialized, components=()):
    counter = _v4_counter.get()
    if counter is None:
        return None
    total, *parts = counter((serialized, *components))
    # Include JSON framing, then reserve space for provider-side message wrapping.
    return total + 128, parts


def display(items):
    framed = any("【" in b.text for b in items)
    names = {}
    previous = {}
    for item in items:
        title = item.slot
        if item.scope == "proposal":
            title = f"拟议走法·{title}"
        if item.scope == "draft":
            title = f"待核草稿·{title}"
        if type(item.source) is Citation:
            citation = item.source
            origin = citation.source
            if origin.domain is Domain.FINAL:
                title = f"本书定稿·{title}"
            elif origin.domain is Domain.COMMISSION:
                title = f"委托原文·{title}"
            if origin.domain is Domain.EXTERNAL:
                number = names.setdefault(origin, len(names) + 1)
                first, last = citation.spans[0], citation.spans[-1]
                gap = origin in previous and first.paragraph > previous[origin] + 1
                previous[origin] = last.paragraph
                label = "（中间有跳读）" if gap else ""
                text = item.text
                if title == "责任原文" and not archived():
                    # Only L01. Preserve all line endings, blank lines and the signed source.
                    parts = re.split(r"(\r\n|\r|\n)", text)
                    for i in range(0, len(parts), 2):
                        parts[i] = f"〔行{i // 2 + 1}〕" + parts[i]
                    text = "".join(parts)
                yield (
                    f"【{title}】原作{number} 第{first.paragraph}段至第{last.paragraph}段{label}\n"
                    + field(text, framed)
                )
                continue
        yield f"【{title}】\n" + field(item.text, framed)


def field(text, framed):
    if framed:
        return f"（UTF-8 共{len(text.encode())}字节）\n{text}"
    return text


def cloud_body(route, system, user, shape):
    """One ordered, compact Cloud envelope for both trimming and the final wire."""
    generation = {
        "maxOutputTokens": route.max_output,
        "thinkingConfig": {"thinkingLevel": route.reasoning.upper()},
        "responseMimeType": "text/plain" if route.format == "text" else "application/json",
    }
    if shape is not None:
        generation["responseSchema"] = shape
    return json.dumps(
        {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": generation,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def deepseek_body(key, route, system, user):
    """One ordered, compact envelope for trimming, approval and replay."""
    require(
        route.provider == "deepseek"
        and route.model in (FLASH, PRO)
        and route.reasoning in ("off", "low", "high", "max")
        and type(route.max_output) is int
        and 1 <= route.max_output <= 393216
        and type(route.window) is int
        and route.max_output < route.window <= 1048576
        and route.format in ("text", "json_object"),
        "deepseek_profile",
    )
    thinking = route.reasoning != "off"
    body = {
        "model": route.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "thinking": {"type": "enabled" if thinking else "disabled"},
    }
    if thinking:
        body["reasoning_effort"] = route.reasoning
    body["max_tokens"] = route.max_output
    body["stream"] = streaming(key)
    if route.format == "json_object":
        body["response_format"] = {"type": "json_object"}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def measure(template, items, budget, output_format):
    route = template.route
    caps = [route.window]
    for value in (budget.service_limit, budget.effective_limit):
        if value is not None:
            require(type(value) is int and value > 0, "invalid_window")
            caps.append(value)
    window = min(caps)
    margin = max((window + 19) // 20, 3000 if template.key.card == "W04" else 0)

    def count(text):
        if not text:
            return 0
        if budget.counter is None:
            return len(text.encode())
        tokens = budget.counter(route, text)
        require(type(tokens) is int and tokens > 0, "counter")
        return tokens

    sections = tuple(display(items))
    user = "\n".join(sections)
    system = template.system
    shape = None
    if output_format:
        require(route.format != "text" and type(output_format) is str, "output_format")
        try:
            shape = json.loads(output_format)
            canonical(shape).encode()
        except (ValueError, RecursionError):
            raise CompileError("output_format") from None
        require(type(shape) is dict and shape, "output_format")
    fmt = 0
    if route.provider == "google":
        serialized = cloud_body(route, system, user, shape)
        if shape is not None:
            fmt = count(canonical(shape))
        # Until a model-specific meter is calibrated, a smaller counter cannot
        # relax the same whole-envelope byte bound enforced at the gateway.
        total = max(len(serialized.encode()), count(serialized))
    else:
        payload = {}
        if shape is not None:
            field_spec = {"type": route.format}
            if route.format == "json_object":
                system += "\n" + template.object_clause + "\n" + output_format
                fmt = count(canonical(system[len(template.system) :])[1:-1])
            else:
                field_spec["json_schema"] = shape
            payload["response_format"] = field_spec
            fmt += count(canonical(field_spec))
        payload["messages"] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        if route.provider == "deepseek" and not archived():
            serialized = deepseek_body(template.key, route, system, user)
            total = max(len(serialized.encode()), count(serialized))
        else:
            total = count(canonical(payload))
    # Preserve literal newlines in messages; JSON escaping itself takes space on the wire.
    parts = tuple(count(canonical(s)[1:-1]) for s in sections)
    if (
        route.provider == "deepseek"
        and not archived()
        and budget.counter is None
        and total + margin + route.max_output > window
    ):
        suffix = system[len(template.system) :]
        retry = recount(serialized, (template.system, suffix, *sections))
        if retry is not None:
            total, (instruction_tokens, fmt, *measured) = retry
            parts = tuple(measured)
            actions = sum(n for b, n in zip(items, parts, strict=True) if b.scope == "tools")
            wrapper = max(0, total - instruction_tokens - fmt - sum(parts))
            return (
                system,
                user,
                Usage(
                    window,
                    margin,
                    route.max_output,
                    instruction_tokens,
                    wrapper,
                    actions,
                    fmt,
                    parts,
                ),
            )
    actions = sum(size for b, size in zip(items, parts, strict=True) if b.scope == "tools")
    instructions = count(canonical(template.system)[1:-1])
    # A non-additive counter can report a larger sum of individual components.
    wrapper = max(0, total - instructions - fmt - sum(parts))
    usage = Usage(window, margin, route.max_output, instructions, wrapper, actions, fmt, parts)
    return system, user, usage
