"""T04. Native annotation request bodies from the actual L01–L03 business schemas."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Action, Receiver, RightsError, Rule, Selection, Use
from novel.gateway.providers import compile_request, matches_messages
from novel.gateway.schema import ReplySchema
from novel.prompts import load_registry
from novel.prompts.compile import Block, External, compile_prompt
from novel.prompts.routes import ARGON, CARBON
from ops.g16_gateway import _STAGES
from tests import test_rights as originals

pytestmark = pytest.mark.offline
SLOTS = {
    "版本": "同一自拟版本。",
    "邻段": "仅展示许可区间。",
    "范围": "核对所示行动。",
    "初读结果": "甲停步。",
    "候选索引": "候选一，区分两人。",
    "问题": "两人是否有连续行动？",
    "读权": "限当前片段。",
    "来源标签": "同一片段。",
    "已核场景": "甲停步。",
}
KEYS = [k for modes in _STAGES.values() for k in modes]


@pytest.mark.parametrize("key", KEYS, ids=lambda k: k.card + "." + k.mode)
def test_case_T04_annotation_cloud_business_schema_and_u12(tmp_path, key):
    cfg = load_config(Path(__file__).parents[1] / "config/gemini.example.toml", environ={})
    who = Receiver(key.card, "google", "global", 60, True, False)
    use = Use(originals.ACTOR, "项目", "summary", Action.ANNOTATE, who)
    index, pin = originals.bundle(tmp_path / "pack")
    reader, ledger = originals.reader(tmp_path, (pin,))
    grant = replace(
        originals.grant(index),
        name="自拟片段的离线标注",
        purpose=use.purpose,
        rules=tuple(Rule(action, originals.MID, receiver) for action, receiver in use.needed()),
    )
    ledger.issue(grant)
    row = Versions("项目", "sample", 1, 0, 1, 1, 1, 1, 1)
    req = Request("项目", key.card, 1, "sample", row, {})
    model = _STAGES[key.card][key]
    schema = ReplySchema(key, model)
    slots = load_registry(key).rounds[key].required
    external_slot = {"L01": "责任原文", "L02": "原段与事件", "L03": "原文"}[key.card]
    blocks = tuple(
        Block(k, SLOTS[k], RecordRef("项目", "自拟", 1, i), "anonymous")
        for i, k in enumerate(slots, 1)
        if k != external_slot
    )

    def build(window):
        return compile_prompt(
            req,
            key,
            blocks,
            receiver=who,
            purpose=use.purpose,
            cutoff=0,
            moment=0,
            external=External(reader, use, (Selection(grant, window),)),
            output_format=schema.output_format,
        )

    clean = build(originals.MID)
    wire = compile_request(cfg.gateway, clean, stream=False)
    assert cfg.gateway.replay and not cfg.gateway.outbound and matches_messages(wire, clean)
    assert wire.route.model == (ARGON if key.card == "L01" else CARBON)
    body = json.loads(wire.body)
    text = body["contents"][0]["parts"][0]["text"]
    quote = clean.reading.citations[0].quote
    assert quote == "灯亮。\n甲停步。\n乙回"
    # L01 labels the responsibility lines on the wire, never in the citation.
    expected = "〔行1〕灯亮。\n〔行2〕甲停步。\n〔行3〕乙回" if key.card == "L01" else quote
    assert text.count(expected) == 1
    assert all(s not in text for s in ("小桥外。", "😀", "乙回头。", "收伞。"))
    shape = body["generationConfig"]["responseSchema"]
    assert shape == json.loads(schema.output_format)
    assert shape["propertyOrdering"] == list(model.model_fields)
    with pytest.raises(RightsError):
        build(originals.FULL)
