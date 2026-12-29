"""Derive provider constraints and examples from strict Pydantic business models."""

import json

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class ReplyError(ValueError):
    """A stable failure category. Never include raw responses or validation errors."""

    def __init__(self, code: str, stage: str):
        super().__init__(code)
        self.code = code
        self.stage = stage


def require(test, code, stage="definition"):
    if not test:
        raise ReplyError(code, stage)


def _branches(cases, selector):
    """Use a literal tag, or disjoint mandatory fields for untagged replies."""
    labels = {}
    merged = {}
    for case in cases:
        fields = case["properties"]
        if selector is None:
            require(not merged.keys() & fields.keys(), "ambiguous_branch")
            label = next(iter(fields))
        else:
            label = fields.get(selector, {}).get("const")
        require(type(label) is str and label and label not in labels, "ambiguous_branch")
        labels[label] = case
        for name, node in fields.items():
            if name == selector:
                merged[name] = {"type": "string", "enum": list(labels)}
            else:
                old = merged.setdefault(name, node)
                if old != node:
                    # The tag selects the actual child schema locally. Present every
                    # admissible object shape to the provider under the shared key.
                    options = old.get("variants", [old])
                    require(
                        node["type"] == "object" and options[0]["type"] == "object",
                        "incompatible_field",
                    )
                    if node not in options:
                        merged[name] = {"variants": [*options, node]}
    return {"type": "object", "properties": merged, "selector": selector, "cases": labels}


_NAMES = {"integer": "整数", "number": "数字", "boolean": "布尔", "string": "字符串"}


def _definition(model):
    require(isinstance(model, type) and issubclass(model, StrictModel), "strict_model_required")
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def expand(spec, seen=()):
        if "$ref" in spec:
            name = spec["$ref"].rsplit("/", 1)[-1]
            require(name in defs and name not in seen, "recursive_reference")
            resolved = expand(defs[name], (*seen, name))
            if "repair_wrap" in spec:
                require(
                    spec["repair_wrap"] is True
                    and resolved["type"] == "object"
                    and "cases" not in resolved,
                    "invalid_repair",
                )
                resolved["repair_wrap"] = True
            return resolved
        if "oneOf" in spec:
            key = spec.get("discriminator", {}).get("propertyName")
            require(key, "missing_selector")
            return _branches([expand(v, seen) for v in spec["oneOf"]], key)
        s = dict(spec)
        s.pop("title", None)
        kind = s.get("type")
        if kind == "object":
            fields = s.get("properties", {})
            require(
                fields
                and s.get("additionalProperties") is False
                and list(fields) == s.get("required"),
                "open_or_default_fields",
            )
            s["properties"] = {n: expand(v, seen) for n, v in fields.items()}
        elif kind == "array":
            require("items" in s, "untyped_array")
            s["items"] = expand(s["items"], seen)
        else:
            require(kind in _NAMES, "unknown_type")
        require(
            "repair_empty" not in s or (s["repair_empty"] is True and kind == "array"),
            "invalid_repair",
        )
        return s

    return expand(raw)


def definition(model, selector):
    if type(model) is not tuple:
        return _definition(model), {None: model}
    require(len(model) >= 2, "missing_branch")
    shape = _branches([_definition(m) for m in model], selector)
    return shape, dict(zip(shape["cases"], model, strict=True))


def _native(node, nullable):
    if "variants" in node:
        return {"anyOf": [_native(v, nullable) for v in node["variants"]]}
    result = {
        k: v
        for k, v in node.items()
        if k not in ("cases", "selector", "repair_empty", "repair_wrap")
    }
    if node["type"] == "array":
        result["items"] = _native(node["items"], nullable)
    elif node["type"] == "object":
        choices = node.get("cases", {})
        fields = {}
        required = []
        for name, sub in node["properties"].items():
            field = _native(sub, nullable)
            common = all(name in s["properties"] for s in choices.values())
            if nullable and not common:
                field = {"anyOf": [field, {"type": "null"}]}
            if common or nullable:
                required.append(name)
            fields[name] = field
        result.update(properties=fields, required=required, additionalProperties=False)
        if choices:
            result["description"] = "；".join(
                f"{label}必填{'、'.join(case['properties'])}" for label, case in choices.items()
            ) + ("。未选栏填 null。" if nullable else "。省去未选栏。")
    return result


def _example(node, name):
    if "cases" in node:
        return _example(next(iter(node["cases"].values())), name)
    if "const" in node:
        return node["const"]
    if "enum" in node:
        return node["enum"][0]
    kind = node["type"]
    if kind == "object":
        return {k: _example(v, k) for k, v in node["properties"].items()}
    if kind == "array":
        return [_example(node["items"], name)]
    return {"integer": 1, "number": 1, "boolean": True, "string": node.get("description", name)}[
        kind
    ]


def _describe(node):
    if "cases" in node:
        return {"分支": {k: _describe(v) for k, v in node["cases"].items()}}
    if node["type"] == "array":
        return [_describe(node["items"])]
    if node["type"] == "object":
        return {"必填项": {k: _describe(v) for k, v in node["properties"].items()}}
    if "enum" in node:
        return {"单选": node["enum"]}
    return _NAMES[node["type"]]


def _google(node):
    """Cloud responseSchema uses a subset of OpenAPI. T03 validates the full model."""
    if "anyOf" in node:
        parts = [v for v in node["anyOf"] if v.get("type") != "null"]
        data = _google(parts[0]) if len(parts) == 1 else {"anyOf": [_google(v) for v in parts]}
        if len(parts) != len(node["anyOf"]):
            data["nullable"] = True
        return data
    data = {"type": node["type"].upper()}
    for name in ("description", "minimum", "maximum", "minItems", "maxItems"):
        if name in node:
            data[name] = node[name]
    if node["type"] == "string":
        options = [node["const"]] if "const" in node else node.get("enum", [])
        if options and all(type(v) is str and v for v in options):
            data["enum"] = options
    if node["type"] == "array":
        data["items"] = _google(node["items"])
    if node["type"] == "object":
        props = {k: _google(v) for k, v in node["properties"].items()}
        data.update(properties=props, propertyOrdering=list(props))
        if node.get("required"):
            data["required"] = node["required"]
    return data


def format_for(shape, mode, nullable, *, example=None, provider=None):
    if provider == "google":
        require(mode == "json_schema", "endpoint_mode")
        data = _google(_native(shape, nullable))
    elif mode == "json_schema":
        data = {"name": "result", "strict": nullable, "schema": _native(shape, nullable)}
    else:
        require(mode == "json_object" and not nullable, "endpoint_mode")
        data = {"示例": example if example is not None else _example(shape, ""), **_describe(shape)}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
