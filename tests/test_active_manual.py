"""Check pinned model settings, prompt text and slot order against the wire."""

import json
from pathlib import Path

import pytest

from novel.bootstrap import config
from novel.core.material import RecordRef
from novel.core.rights import Receiver
from novel.gateway.providers import compile_request
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, compile_prompt
from tests.test_dispatch_authority import REQUEST

pytestmark = pytest.mark.offline
TEMPLATE = Path("config/deepseek.example.toml")
WHO = Receiver("I01", "deepseek", "cn", 0, True, True)


def test_case_T04_cards_to_compiled_official_messages():
    data = json.loads(Path("prompts/cards.v1.json").read_bytes())
    cards = {row["code"]: row["paragraphs"] for row in data["cards"]}
    profiles = json.loads(Path("tests/fixtures/role-wire.json").read_bytes())
    from ops.story_gateway import standard_roles

    cfg = config.load_config(TEMPLATE, environ={})
    for card in ("W04", "P07", "W01", "I01", "L04", "V01", "P08", "V04"):
        key = RoundKey(card)
        role = next(role for role in standard_roles(WHO) if role.schema.key == key)
        records = tuple(
            Block(slot, "书架有七层。", RecordRef("项目", "场景", n, 1))
            for n, slot in enumerate(load_registry().rounds[key].required, 1)
        )
        compiled = compile_prompt(
            REQUEST,
            key,
            records,
            receiver=role.receiver,
            purpose=role.purpose,
            cutoff=0,
            moment=1,
            output_format=role.schema.output_format,
        )
        wire = compile_request(cfg.gateway, compiled, stream=role.stream)
        body = json.loads(wire.body)
        profile = profiles[card]
        fmt, reasoning = profile["format"], profile["reasoning"]
        assert compiled.template.route.window == profile["window"]
        assert body["max_tokens"] == profile["max_output"]
        assert body["model"] == profile["model"]
        assert body["thinking"] == {"type": "disabled" if reasoning == "off" else "enabled"}
        assert body.get("reasoning_effort") == (None if reasoning == "off" else reasoning)
        assert "tools" not in body and "temperature" not in body and "top_p" not in body
        assert body["stream"] == (card in ("W04", "V04"))
        assert body.get("response_format") == (
            {"type": "json_object"} if fmt == "json_object" else None
        )
        instructions = cards[card]
        if card == "P07":
            instructions = instructions[:2] + instructions[3:]
        system = [*cards["B02" if fmt == "text" else "B01"], *instructions]
        slots = profile["slots"]
        if fmt == "json_object":
            clause = data["object_clause"]
            assert "JSON" in clause
            system.extend([clause, role.schema.output_format])
        assert body["messages"] == [
            {"role": "system", "content": "\n".join(system)},
            {"role": "user", "content": "\n".join(f"【{s}】\n书架有七层。" for s in slots)},
        ]
