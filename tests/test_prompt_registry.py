import hashlib
import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import docx
import pytest

from novel.core.material import Request, Versions
from novel.prompts import RegistryError, RoundKey, load_registry
from novel.prompts.catalog import check_catalog
from novel.prompts.registry import decode
from ops.prompts.author import extract_cards, verify

pytestmark = pytest.mark.offline
ROOT = Path(__file__).resolve().parents[1]
CARDS = {r["code"]: r for r in json.loads((ROOT / "prompts/cards.v1.json").read_bytes())["cards"]}
KEYS = set(CARDS)
# Snapshot of the approved instruction bodies, including paragraph boundaries.
ORIGINAL = "a5d3045e68b39527b514588e2958988581e97eb7e0a20a49140227ecda65c7f1"


@pytest.fixture(scope="module")
def registry():
    return load_registry()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def test_case_T01_all_instructions_and_owners(registry):
    assert set(registry.cards) == KEYS
    texts = {code: card.text for code, card in registry.cards.items()}
    assert (
        sha(json.dumps(texts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
        == ORIGINAL
    )
    assert all(card.paragraphs and all(card.paragraphs) for card in registry.cards.values())
    for code, card in registry.cards.items():
        assert card.code == code and card.text == "\n".join(card.paragraphs)
        assert sha(card.text.encode()) == card.digest
        target = CARDS[code]
        assert card.section == target["section"] and card.title == target["title"]
        assert card.targets == target["targets"]
        assert not any(
            x in card.text for x in ("程序接收后　", "调用时机　", "携带材料　", "发给模型的指令")
        )
        assert any(key.card == code for key in registry.rounds)
    with pytest.raises(TypeError):
        registry.cards["B01"] = None
    with pytest.raises(TypeError):
        registry.cards["B01"].targets["接线"] = "other"
    with pytest.raises(FrozenInstanceError):
        registry.cards["W04"].paragraphs = ("injected",)


def test_case_T01_pinned_runtime_modes_and_dynamic_instructions(registry):
    report = verify()
    assert report["rounds"] == len(registry.rounds)
    assert report["cards"] == len(registry.cards)
    assert report["paragraphs"] == sum(len(c.paragraphs) for c in registry.cards.values())


def test_case_T01_no_word_or_dev_dependencies_at_runtime(tmp_path):
    code = """import sys
sys.modules['docx'] = None
from novel.prompts import load_registry
assert 'W04' in load_registry().cards and 'ops.prompts.author' not in sys.modules"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code],
        timeout=10,
        cwd=tmp_path,
        capture_output=True,
        env={"PATH": os.defpath, "NOVEL_ARCHITECTURE_DOCX": str(tmp_path / "absent.docx")},
        check=False,
    )
    assert result.returncode == 0 and not result.stdout and not result.stderr
    assert not list(tmp_path.iterdir())


def test_case_T01_reject_tampered_manifest():
    data = (ROOT / "prompts/cards.v1.json").read_bytes()
    assert decode(data).cards.keys() == KEYS
    for changed in (
        data + b" ",
        data.replace("只交".encode(), "多交".encode(), 1),
        data.replace(b'"B01"', b'"B02"', 1),
        data.replace(b'"T01"', b'"T99"', 1),
    ):
        assert changed != data
        with pytest.raises(RegistryError):
            decode(changed)


def fixture_document(registry):
    document = docx.Document()
    for style in ("Prompt Label", "Prompt Data", "Prompt Guide", "Prompt Text"):
        document.styles.add_style(style, docx.enum.style.WD_STYLE_TYPE.PARAGRAPH)
    items = {}
    for code, card in registry.cards.items():
        label = document.add_paragraph(code + "　" + card.title, "Prompt Label")
        for field in ("调用时机", "携带材料", "可用工具"):
            document.add_paragraph(field + "　不发送", "Prompt Data")
        guide = document.add_paragraph("发给模型的指令", "Prompt Guide")
        for line in card.paragraphs:
            body = document.add_paragraph(line[:1], "Prompt Text")
            body.add_run(line[1:])
        end = document.add_paragraph("程序接收后　不发送", "Prompt Data")
        items[code] = (label, guide, body, end)
    return document, items


def test_case_T01_dev_exact_boundaries(registry):
    doc, items = fixture_document(registry)
    records = extract_cards(doc)
    assert records == {code: (card.title, card.paragraphs) for code, card in registry.cards.items()}
    _, _, body, _ = items["B01"]
    body.add_run(" ")
    assert extract_cards(doc)["B01"][1][0].endswith(" ")


@pytest.mark.parametrize("part", ["duplicate", "guide", "text", "end", "stray"])
def test_case_T01_dev_broken_boundaries(registry, part):
    doc, items = fixture_document(registry)
    label, guide, body, end = items["B02"]
    if part == "duplicate":
        label.text = items["B01"][0].text
    elif part == "guide":
        guide.text = "说明"
    elif part == "text":
        body.style = "Normal"
    elif part == "end":
        end.text = "其他说明"
    else:
        doc.add_paragraph("不可混入", "Prompt Text")
    with pytest.raises(ValueError):
        extract_cards(doc)


def test_case_T01_no_dispatch_bad_ref_or_unimplemented_consumer(registry):
    for key, spec in registry.rounds.items():
        assert spec.key == key and not spec.enabled
        assert spec.consumer and spec.protocol
        with pytest.raises(RegistryError):
            registry.require_dispatch(key)
    rounds = tuple(registry.rounds.values())
    spec = registry.rounds[RoundKey("I01")]
    for invalid in (
        [*rounds, spec],
        [replace(x, consumer="Z99") if x == spec else x for x in rounds],
        [replace(x, enabled=True) if x == spec else x for x in rounds],
        [replace(x, tables=("missing",)) if x == spec else x for x in rounds],
        [x for x in rounds if x != spec],
    ):
        with pytest.raises(RegistryError):
            check_catalog(registry.cards, registry.tables, invalid, {})
    for key in (RoundKey("W04", "typo"), RoundKey("P07", "trial", 2), RoundKey("P02", "pair", 2)):
        with pytest.raises(RegistryError):
            registry.resolve(key)
    with pytest.raises(RegistryError):
        RoundKey("I01", "main", True)


def test_case_T01_prefix_and_specialty_isolation(registry):
    assert registry.resolve(RoundKey("P05")).parts == ("B01", "P05")
    for addon in ("S02", "S07"):
        assert registry.resolve(RoundKey("P05"), addons=(addon,)).parts == ("B01", "P05", addon)
    for code in ["B01", "B02", "B03", "B04", "L08", *[f"S{i:02d}" for i in range(1, 9)]]:
        with pytest.raises(RegistryError):
            registry.resolve(RoundKey(code))
    for key, addons in [
        (RoundKey("P05"), ("S02", "S07")),
        (RoundKey("W04"), ("S02",)),
        (RoundKey("W04"), ("B01",)),
        (RoundKey("W04"), ("L08",)),
    ]:
        with pytest.raises(RegistryError):
            registry.resolve(key, addons=addons)
    for key, spec in registry.rounds.items():
        if spec.kind in {"prefix", "attachment", "repair", "reserved"}:
            continue
        result = registry.resolve(key, external=spec.external == "required")
        assert result.parts[0] == ("B02" if key.card in {"W04", "V04", "V05"} else "B01")
        assert not ("B01" in result.parts and "B02" in result.parts)
        assert result.route.model in {"deepseek-flash", "deepseek-v4-pro"}
        assert spec.required and spec.returns and spec.failure
        assert result.route.max_output < result.route.window
        if spec.kind == "text":
            assert result.route.format == "text" and not spec.actions


def test_case_T01_authorized_reader_only(registry):
    for key in [RoundKey("P01", "alternate"), RoundKey("P03", "alternate")]:
        with pytest.raises(RegistryError):
            registry.resolve(key)
        result = registry.resolve(key, external=True)
        assert result.parts == ("B01", key.card, "L08")
        assert result.route.model == "deepseek-v4-pro" and result.route.max_output == 32768
    read = registry.resolve(RoundKey("P05", "merge"), external=True, addons=("S02",))
    assert read.parts == ("B01", "P05", "S02", "L08")
    assert registry.resolve(RoundKey("P07", "merge"), external=True).parts[-1] == "L08"
    assert registry.resolve(RoundKey("W04"), external=True).parts == ("B02", "W04", "L08")
    assert registry.resolve(RoundKey("W04")).parts == ("B02", "W04")
    for key in [
        RoundKey("P01"),
        RoundKey("P07", "compare"),
        RoundKey("V04"),
        RoundKey("A01"),
        RoundKey("A02"),
        RoundKey("W01"),
        RoundKey("L06", "batch"),
    ]:
        with pytest.raises(RegistryError):
            registry.resolve(key, external=True)


def test_case_T01_decision_separation_and_questions(registry):
    consult = registry.resolve(RoundKey("B03", "P05"))
    assert consult.parts == ("B01", "B03") and consult.route.model == "deepseek-v4-pro"
    assert consult.route.max_output == 4096 and consult.route.reasoning == "low"
    assert registry.resolve(RoundKey("B03", "P01.alternate")).route.model == "deepseek-v4-pro"
    for host in ("W02", "W03", "P04", "L04", "L05", "W04", "A01"):
        with pytest.raises(RegistryError):
            registry.resolve(RoundKey("B03", host))
    assert registry.rounds[RoundKey("L05", "gather")].actions == ("查范例", "扩读原作")
    assert not registry.rounds[RoundKey("L05", "select")].actions
    assert len(registry.questions) == 6
    for key in (RoundKey("L02"), RoundKey("L06", "batch"), RoundKey("L06", "merge")):
        for item, text in registry.questions.items():
            result = registry.resolve(key, focus=item)
            assert result.task_question == text and text not in result.system
    for mode in ("stop", "contrast"):
        result = registry.resolve(RoundKey("L06", mode))
        assert result.task_question and result.task_question not in result.system
        with pytest.raises(RegistryError):
            registry.resolve(RoundKey("L06", mode), focus="双向关系")
    with pytest.raises(RegistryError):
        registry.resolve(RoundKey("W04"), focus="双向关系")


def test_case_T01_p07_conditional_and_request_revision(registry):
    card = registry.cards["P07"]
    regular = registry.resolve(RoundKey("P07"))
    compared = registry.resolve(RoundKey("P07", "compare"))
    assert card.paragraphs[2] not in regular.system and card.paragraphs[3] in regular.system
    assert card.text in compared.system and compared.digest != regular.digest
    request = Request("B", "run", 1, "req", Versions("B", "snap", 1, 0, 0, 0, 1, 0, 0), {})
    assert registry.for_request(request, RoundKey("P07")) == regular
    with pytest.raises(RegistryError):
        registry.for_request(
            replace(request, expected=replace(request.expected, instruction=2)), RoundKey("P07")
        )
    assert registry.resolve(RoundKey("V02", "escalated")).route.max_output == 24576
    assert registry.resolve(RoundKey("V02")).route.max_output == 24576


def test_case_T01_format_retry_exactly_once(registry):
    normal = registry.resolve(RoundKey("V02"))
    retry = registry.format_retry(normal, reason="structure")
    assert retry.route == normal.route and retry.parts == (*normal.parts, "B04")
    assert retry.system == normal.system + "\n" + registry.cards["B04"].text
    assert retry.route.format == "json_object" and "JSON" in retry.object_clause
    for invalid in (retry, registry.resolve(RoundKey("W04")), replace(normal, system="bad")):
        with pytest.raises(RegistryError):
            registry.format_retry(invalid, reason="structure")
    for reason in ("multiple", "unknown_target", "truncated", "refusal", "mixed"):
        with pytest.raises(RegistryError):
            registry.format_retry(registry.resolve(RoundKey("W03")), reason=reason)


@pytest.mark.parametrize(
    "provider,model,keys",
    [
        ("kimi", "kimi-k3.1-pro", "W03 W04 V04 V05 A01 L06"),
        (
            "qwen",
            "qwen4-max",
            "I01 I04 P01 P03 P04 P05 P06 P07 P08 F01 F02 F03 L01 L02 L04 L05 W02 V01",
        ),
        (
            "deepseek",
            "deepseek-v4-pro",
            "I02 I03 L03 L07 P02 P09 A02 W01 W05 W06 V02 V03 V06 F04 F05",
        ),
    ],
)
def test_case_T01_model_roles_and_route_changes(archived_plan, provider, model, keys):
    registry = load_registry()
    for code in keys.split():
        entries = [
            s
            for k, s in registry.rounds.items()
            if k.card == code and k.mode != "alternate" and s.kind != "reserved"
        ]
        assert entries and all(
            (e.route.provider, e.route.model) == (provider, model) for e in entries
        )
    target = entries[0]
    malformed = replace(target, route=replace(target.route, model="other"))
    with pytest.raises(RegistryError):
        check_catalog(
            registry.cards,
            registry.tables,
            [malformed if s == target else s for s in registry.rounds.values()],
            {},
        )


def test_case_T01_every_role_can_only_use_its_own_operations(registry):
    assert set(registry.tables["4.13"].items) == {
        "可以执笔",
        "补查前情",
        "请求范例",
        "提请规划",
        "退回任务",
    }
    assert registry.rounds[RoundKey("W03", "revision")].actions == ()
    assert registry.rounds[RoundKey("B03", "I03")].actions == ("回读原段",)
    assert "请求范例" not in registry.rounds[RoundKey("B03", "P05")].actions
    assert "请求范例" in registry.rounds[RoundKey("B03", "P05.after")].actions
    for spec in registry.rounds.values():
        assert not spec.actions or (
            spec.kind == "decision" and set(spec.actions) <= registry.tools.keys()
        )
    for bad in ("true", 1, None):
        with pytest.raises(RegistryError):
            registry.resolve(RoundKey("W04"), external=bad)
    base = registry.resolve(RoundKey("W04"))
    example = registry.resolve(RoundKey("W04"), external=True)
    assert base.digest != example.digest and registry.cards["L08"].text not in base.system


def test_case_T01_merge_requires_own_plan_but_independent_alternative_is_blind(registry):
    def required(code, mode="main"):
        return registry.rounds[RoundKey(code, mode)].required

    assert required("P07", "merge") == (*required("P07"), "本案", "获准变化或阅读材料")
    assert required("P05", "merge") == (*required("P05"), "本案")
    assert required("P01", "merge") == (*required("P01"), "分段计划")
    for code in ("P01", "P03"):
        alternate = registry.rounds[RoundKey(code, "alternate")]
        assert alternate.required == (*required(code), "问题")
        assert not {"本案", "甲案", "分段计划"} & set(alternate.required + alternate.optional)

    key = RoundKey("P07", "merge")
    rounds = dict(registry.rounds)
    rounds[key] = replace(rounds[key], required=(*required("P07"), "获准变化或阅读材料"))
    with pytest.raises(RegistryError, match="unapproved_round"):
        check_catalog(registry.cards, registry.tables, rounds.values())
