"""Check pinned prompt resources and parse optional structured prompt documents."""

import hashlib
import re
from pathlib import Path

from docx.text.paragraph import Paragraph

OUTPUT = Path(__file__).resolve().parents[2] / "prompts/cards.v1.json"
LABEL = re.compile(r"([A-Z][0-9]{2})　(.+)")


def _check(ok, code):
    if not ok:
        raise ValueError(code)


def extract_cards(document):
    """Treat tables and unrelated paragraphs as hard boundaries. No text trimming."""
    result = {}
    blocks = [
        (node.style.name, node.text) if isinstance(node, Paragraph) else ("table", "")
        for node in document.iter_inner_content()
    ]
    i = 0
    while i < len(blocks):
        style, label = blocks[i]
        match = LABEL.fullmatch(label) if style == "Prompt Label" else None
        if not match:
            _check(
                style not in {"Prompt Text", "Prompt Guide", "Prompt Data"},
                f"unexpected_card_block_{i + 1}",
            )
            i += 1
            continue
        code, title = match.groups()
        _check(code not in result, f"duplicate_{code}")
        _check(i + 6 < len(blocks), f"truncated_{code}")
        for j, field in enumerate(("调用时机", "携带材料", "可用工具"), 1):
            name, text = blocks[i + j]
            _check(
                name == "Prompt Data" and text.startswith(field + "　"), f"missing_header_{code}"
            )
        _check(blocks[i + 4] == ("Prompt Guide", "发给模型的指令"), f"missing_start_{code}")
        i += 5
        lines = []
        while i < len(blocks) and blocks[i][0] == "Prompt Text":
            line = blocks[i][1]
            _check(line and "\r" not in line and "\n" not in line, f"invalid_line_{code}")
            lines.append(line)
            i += 1
        _check(
            lines
            and i < len(blocks)
            and blocks[i][0] == "Prompt Data"
            and blocks[i][1].startswith("程序接收后　"),
            f"missing_end_{code}",
        )
        result[code] = (title, tuple(lines))
        i += 1
    _check(bool(result), "missing_cards")
    return result


def verify(path: Path = OUTPUT):
    from novel.prompts.registry import decode

    committed = path.read_bytes()
    from novel.prompts.registry import load_registry
    from novel.prompts.routes import ARGON, CARBON, model_plan

    with model_plan("deepseek"):
        registry = decode(committed)
    with model_plan("gemini"):
        reserve = load_registry()
        _check(
            reserve.cards.keys() == registry.cards.keys()
            and reserve.rounds.keys() == registry.rounds.keys(),
            "reserve_roles",
        )
        _check(
            all(not r.route or r.route.model in (ARGON, CARBON) for r in reserve.rounds.values()),
            "reserve_models",
        )
    return {
        "cards": len(registry.cards),
        "paragraphs": sum(len(c.paragraphs) for c in registry.cards.values()),
        "rounds": len(registry.rounds),
        "sha256": hashlib.sha256(committed).hexdigest(),
    }
