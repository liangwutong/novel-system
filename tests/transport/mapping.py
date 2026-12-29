"""Map only pinned identifier paths and compiler-reported token positions."""

import hashlib
import json
from copy import deepcopy

from novel.core.runtime import LogicalKey, RuntimeViolation


class ReplayMismatch(LookupError):
    """Report one registered field or codepoint position, never input values."""


def require(condition, code):
    if not condition:
        raise ReplayMismatch(code)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _pairs(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate_field")
    return obj


def decode(raw):
    return json.loads(raw, object_pairs_hook=_pairs)


def compare(expected, actual, path):
    require(type(expected) is type(actual), path)
    if type(expected) is dict:
        for name in sorted(expected):
            field = f"{path}.{name}"
            require(name in actual, field)
            compare(expected[name], actual[name], field)
        require(len(expected) == len(actual), path + ".extra")
    elif type(expected) is list:
        for i, (left, right) in enumerate(zip(expected, actual, strict=False)):
            compare(left, right, f"{path}[{i}]")
        require(len(expected) == len(actual), path + ".length")
    elif type(expected) is str and expected != actual:
        i = next(
            (i for i, (a, b) in enumerate(zip(expected, actual, strict=False)) if a != b),
            min(len(expected), len(actual)),
        )
        raise ReplayMismatch(f"{path}@{i}")
    else:
        require(expected == actual, path)


def aliases_for(event, ids):
    aliases = {}
    seen = set()
    for name, binding in event["bindings"].items():
        key = LogicalKey(*binding["key"])
        try:
            value = ids.resolve(key)
            require(ids.key_for(key.domain, value) == key, "unbound_identifier")
        except RuntimeViolation:
            raise ReplayMismatch("unbound_identifier") from None
        original = None
        for path in binding["paths"]:
            require(
                path[0] == "context" and len(path) > 1 and tuple(path) not in seen,
                "identifier_path",
            )
            seen.add(tuple(path))
            node = event["request"]
            for step in path:
                node = node[step]
            require(
                type(node) in (int, str) and (original is None or node == original), "identifier"
            )
            original = node
        require(original is not None, "unbound_identifier")
        require(
            all(
                a[2] != key and (a[2].domain != key.domain or a[0] != original)
                for a in aliases.values()
            ),
            "duplicate_identifier",
        )
        if type(original) is int:
            require(
                value.isascii() and value.isdecimal() and str(int(value)) == value, "identifier"
            )
            value = int(value)
        aliases[name] = (original, value, key)
    return aliases


def splice(text, marks, aliases, *, reverse=False, fault=None):
    parts = []
    mapped = []
    end = delta = 0
    for name, start in marks:
        old, new, _ = aliases[name]
        if reverse:
            old, new = new, old
        if fault and name == fault["from"]:
            new = aliases[fault["to"]][1]
        old, new = str(old), str(new)
        require(
            type(start) is int and start >= end and text.startswith(old, start), "alias_position"
        )
        require(json.dumps(new, ensure_ascii=False)[1:-1] == new, "identifier_encoding")
        parts.extend((text[end:start], new))
        mapped.append([name, start + delta])
        delta += len(new) - len(old)
        end = start + len(old)
    return "".join((*parts, text[end:])), mapped


def project(packet, event, aliases, *, reverse=False):
    # Check hashes over original bytes before touching references, then hash
    # the projected body. Never decode and reorder the provider's wire object.
    data = deepcopy(packet)
    require(digest(data["body"].encode()) == data["body_sha256"], "body_sha256")
    for name, binding in event["bindings"].items():
        old, new, _ = aliases[name]
        if reverse:
            old, new = new, old
        for path in binding["paths"]:
            target = data
            for step in path[:-1]:
                target = target[step]
            actual = target[path[-1]]
            require(
                type(actual) is type(old) and actual == old,
                "identifier." + ".".join(map(str, path)),
            )
            target[path[-1]] = new
    data["body"], data["marks"] = splice(data["body"], data["marks"], aliases, reverse=reverse)
    data["body_sha256"] = digest(data["body"].encode())
    return data


def check_evidence(frames, materials):
    if frames[0].startswith(b"data: "):
        parts = [decode(line[6:]) for line in frames if line.strip() != b"data: [DONE]"]
        content = "".join(c["delta"].get("content", "") for item in parts for c in item["choices"])
    else:
        content = decode(frames[0])["choices"][0]["message"]["content"]

    def cited(obj):
        if type(obj) is dict:
            if {"材料别号", "段号", "引句"} <= obj.keys():
                yield obj
            for v in obj.values():
                yield from cited(v)
        if type(obj) is list:
            for v in obj:
                yield from cited(v)

    evidence = list(cited(decode(content)))
    require(evidence, "missing_evidence")
    for item in evidence:
        lines = [
            m
            for m in materials
            if m["alias"] == item["材料别号"] and m["paragraph"] == item["段号"]
        ]
        quote = item["引句"]
        require(
            type(item["段号"]) is int
            and item["段号"] >= 1
            and len(lines) == 1
            and type(quote) is str
            and quote
            and lines[0]["text"].find(quote) == lines[0]["text"].rfind(quote) >= 0,
            "wrong_evidence",
        )


def frames_for(event, aliases, materials):
    marks = [[] for _ in event["frames"]]
    for name, frame, offset in event["output_marks"]:
        require(type(frame) is int and 0 <= frame < len(marks), "frame_index")
        marks[frame].append((name, offset))

    def restore(fault=None):
        return tuple(
            splice(frame, positions, aliases, fault=fault)[0].encode()
            for frame, positions in zip(event["frames"], marks, strict=True)
        )

    frames = restore()
    if event["evidence"]:
        check_evidence(frames, materials)
    fault = event["fault"]
    if fault is None:
        return frames
    require(aliases[fault["from"]][2].domain == aliases[fault["to"]][2].domain, "fault_scope")
    broken = restore(fault)
    require(broken != frames, "fault_not_applied")
    return broken
