"""T03. A protocol for one registered round, with no dispatch or tool execution."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from threading import Lock

from pydantic import ValidationError

from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, Budget, Compiled
from novel.prompts.compile.model import canonical
from novel.prompts.compile.render import measure
from novel.prompts.routes import FLASH, allows, archived

from .definition import ReplyError, StrictModel, definition, format_for, require

__all__ = ["Accepted", "Repair", "Reply", "ReplyError", "ReplySchema", "StrictModel"]


@dataclass(frozen=True, slots=True)
class Reply:
    content: str = field(repr=False)
    finish_reason: str
    tool_calls: tuple = field(default=(), kw_only=True, repr=False)
    refusal: bool = field(default=False, kw_only=True)


@dataclass(frozen=True, slots=True)
class Accepted:
    kind: str
    value: StrictModel | str = field(repr=False)
    choice: str | None = None


def _body(reply):
    require(
        type(reply) is Reply and type(reply.refusal) is bool and type(reply.tool_calls) is tuple,
        "invalid_reply",
        "response",
    )
    require(not reply.refusal and reply.finish_reason != "content_filter", "refusal", "response")
    require(reply.finish_reason != "length", "truncated", "response")
    if reply.tool_calls or reply.finish_reason == "tool_calls":
        raise ReplyError("mixed" if reply.content else "unexpected_tool", "response")
    require(reply.finish_reason == "stop", "unfinished", "response")
    require(type(reply.content) is str and reply.content.strip(), "empty", "response")
    try:
        reply.content.encode()
    except UnicodeError:
        pass
    else:
        return reply.content
    raise ReplyError("encoding", "response")


def _pairs(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate_key", "response")
    return obj


def _parse(text):
    try:
        obj = json.loads(text, object_pairs_hook=_pairs)
        canonical(obj).encode()
    except ReplyError:
        raise
    except (ValueError, RecursionError):
        pass
    else:
        require(type(obj) is dict, "object_required", "response")
        return obj
    raise ReplyError("invalid_json", "response")


def _normalize(node, obj, nullable, gaps, path=""):
    """Remove only declared null placeholders. Leave all other fields for strict validation."""
    if node["type"] == "array" and type(obj) is list:
        for i, value in enumerate(obj, 1):
            _normalize(node["items"], value, nullable, gaps, f"{path}[{i}]")
    if node["type"] != "object" or type(obj) is not dict:
        return
    label = None
    if "cases" in node:
        if node["selector"] is None:
            label = next(
                (k for k, v in node["cases"].items() if v["properties"].keys() == obj.keys()), None
            )
        else:
            label = obj.get(node["selector"])
        require(type(label) is str and label in node["cases"], "invalid_choice", "schema")
        branch = node["cases"][label]
        if nullable:
            for name in node["properties"]:
                if name not in branch["properties"]:
                    require(name in obj and obj[name] is None, "invalid_placeholder", "adapter")
                    del obj[name]
                elif name in obj:
                    require(obj[name] is not None, "selected_null", "adapter")
        node = branch
    for name, child in node["properties"].items():
        here = f"{path}.{name}" if path else name
        if name in obj:
            _normalize(child, obj[name], nullable, gaps, here)
        elif child.get("repair_empty"):
            # This projection can only qualify an original for B04. Never accept
            # the projected answer, nor let it introduce facts during a retry.
            obj[name] = []
            gaps.append(here + " 缺少已确定为空的列表")
        elif child.get("repair_wrap"):
            # Only the wrapper may be absent. No missing facts, collisions or extra values.
            keys = child["properties"].keys()
            if keys and keys == obj.keys() - node["properties"].keys():
                obj[name] = {k: obj.pop(k) for k in keys}
                gaps.append(here + " 字段齐全，需原值移入同名对象")
    return label


def _validated(model, obj):
    try:
        return model.model_validate(obj, strict=True)
    except ValidationError as error:
        kinds = {e["type"] for e in error.errors(include_input=False, include_context=False)}
    # Leave the original error (which retains provider input) out of the exception chain.
    if "extra_forbidden" in kinds:
        raise ReplyError("extra_field", "schema")
    if "missing" in kinds:
        raise ReplyError("missing_field", "schema")
    raise ReplyError("invalid_fields", "schema")


def _plan_review_example(scope):
    # Generic array examples would list unresolved defects alongside “可采用”.
    return dict(
        核对项=[
            dict(
                类别="行动",
                编号=1,
                原句="行动描述原文",
                计划落点="行动简称",
                必要前提=[],
                依据或待写位置="第1章",
                受影响范围=scope,
                判定="成立",
                理由="本项无额外前提，指定行动可达成预期结果。",
            )
        ],
        结论="可采用",
        处理范围=dict(
            适用范围=scope,
            受影响行动=[],
            受影响要求=[],
            断处="无",
            最小改处="无",
            待查事项=[],
            互斥原话=[],
        ),
    )


class ReplySchema:
    """Declare each business shape once. No registration side effects."""

    def __init__(self, key: RoundKey, model=None, *, selector="决定", nullable=False, route=None):
        self._registry = load_registry(key)
        require(type(key) is RoundKey and key in self._registry.rounds, "unknown_round")
        spec = self._registry.rounds[key]
        require(spec.route is not None, "not_independent")
        untagged = (
            selector is None and not nullable and spec.kind == "work" and type(model) is tuple
        )
        require(
            type(nullable) is bool and (untagged or type(selector) is str and selector),
            "invalid_config",
        )
        if route is not None:
            require(allows(key, route), "invalid_route")
            spec = replace(spec, route=route)
        self.route = spec.route
        self.key = key
        self._spec = spec
        self._selector = selector
        self._nullable = nullable
        if spec.kind == "text":
            require(model is None and not nullable, "text_only")
            self.output_format = ""
            return
        self._shape, self._models = definition(model, selector)
        if spec.kind == "decision":
            field_spec = self._shape["properties"].get(selector, {})
            require(
                field_spec.get("type") == "string"
                and ("enum" in field_spec or "const" in field_spec),
                "decision_selector",
            )
        example = None
        if key.card == "W01" and spec.route.model == FLASH:
            # The scope must denote an actual item. Keep archived provider contracts intact.
            example = {"条目": [{"范围": "件1", "决定": "可发送"}]}
        if (
            key.card == "L01"
            and not archived()
            and spec.route.model == FLASH
            and hasattr(model, "json_example")
        ):
            example = model.json_example()
        if key.card == "P02" and not archived() and spec.route.provider == "deepseek":
            scopes = {"book": "全书", "volume": "第1卷", "chapter": "第1章", "closing": "收束"}
            # T10 uses the same round with a two-field probe, never a review.
            if key.mode in scopes and "核对项" in self._shape["properties"]:
                example = _plan_review_example(scopes[key.mode])
        self.output_format = format_for(
            self._shape, spec.route.format, nullable, example=example, provider=spec.route.provider
        )

    def receive(
        self, compiled: Compiled, reply: Reply, *, check: Callable, budget: Budget | None = None
    ):
        """check is a pure, per-role semantic check on a validated value, including target and scope."""
        require(
            type(compiled) is Compiled
            and compiled.template.key == self.key
            and compiled.template.route == self._spec.route
            and compiled.output_format == self.output_format
            and "B04" not in compiled.template.parts,
            "contract_mismatch",
            "approval",
        )
        return self._receive(compiled, reply, check, budget=budget)

    def _receive(self, compiled, reply, check, *, budget=None, expected=None):
        text = _body(reply)
        if self._spec.kind == "text":
            require(check(text) is True, "semantic_rejection", "semantic")
            return Accepted("text", text)

        wrapped = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", text, re.DOTALL)
        obj = _parse(wrapped.group(1) if wrapped else text)
        gaps = []
        label = _normalize(self._shape, obj, self._nullable, gaps)
        content = canonical(obj)
        value = _validated(self._models[label], obj)
        require(
            canonical(value.model_dump(mode="json", by_alias=True)) == content, "coercion", "schema"
        )
        choice = None
        if self._spec.kind == "decision":
            choice = obj[self._selector]
            require(type(choice) is str, "invalid_choice", "schema")
            if choice in self._spec.actions or self.key.card in {"B03", "L05"}:
                exits = {"B03": ("继续", "退回"), "L05": ("结束取材",)}
                require(
                    (choice in self._spec.actions and choice in compiled.tools)
                    or choice in exits.get(self.key.card, ()),
                    "forbidden_action",
                    "semantic",
                )

        if expected is not None:
            require(not wrapped and not gaps, "repair_failed", "repair")
            require(content == expected, "changed_answer", "repair")
        require(check(value) is True, "semantic_rejection", "semantic")
        if wrapped or gaps:
            detail = "。".join(gaps) + "。" if gaps else "回复外层多出代码围栏。"
            prompt = _repair_prompt(self._registry, compiled, text, detail, budget)
            return Repair(prompt, self, compiled, content)
        return Accepted(self._spec.kind, value, choice)


def _repair_prompt(registry, original, text, detail, budget):
    template = registry.format_retry(original.template, reason="structure")
    slots = registry.rounds[RoundKey("B04")].required
    material = (original.user, text, detail, "原岗位要求的完整 JSON 对象，保留原决定、目标和原句。")
    source_fingerprint = original.fingerprint
    blocks = tuple(
        Block(name, body, template.key, "repair", reason=source_fingerprint)
        for name, body in zip(slots, material, strict=True)
    )
    if budget is None:
        budget = Budget()
    require(type(budget) is Budget, "invalid_budget", "repair")
    limit = original.usage.window
    if budget.effective_limit is not None:
        require(
            type(budget.effective_limit) is int and budget.effective_limit > 0,
            "invalid_budget",
            "repair",
        )
        limit = min(limit, budget.effective_limit)
    system, user, usage = measure(
        template, blocks, replace(budget, effective_limit=limit), original.output_format
    )
    require(usage.fits, "repair_budget", "repair")
    return replace(
        original,
        template=template,
        system=system,
        user=user,
        manifest=blocks,
        tools=(),
        usage=usage,
    )


@dataclass(frozen=True, slots=True)
class Repair:
    """One local correction attempt. The gateway separately persists its attempt identity."""

    prompt: Compiled = field(repr=False)
    _schema: ReplySchema = field(repr=False)
    _original: Compiled = field(repr=False)
    _expected: str = field(repr=False)
    _claimed: Lock = field(default_factory=Lock, init=False, repr=False)

    def receive(self, reply: Reply, *, approved: str, check: Callable) -> Accepted:
        require(
            type(approved) is str and approved == self.prompt.fingerprint,
            "new_approval_required",
            "approval",
        )
        require(self._claimed.acquire(blocking=False), "repair_exhausted", "repair")
        return self._schema._receive(self._original, reply, check, expected=self._expected)
