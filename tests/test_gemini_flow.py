"""Complete business schemas, grant-specific reading and synthetic book replay."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from novel.book.extract import Extraction
from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef
from novel.core.rights import Action, Receiver, Rule, Selection
from novel.core.runtime import Scope
from novel.gateway.budget import Accounting, Ledger, Limits, Policy
from novel.gateway.budget.gemini import global_price
from novel.gateway.dispatch.authority import Authority
from novel.gateway.providers import compile_request
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, External, compile_prompt
from novel.prompts.routes import ARGON, CARBON, primary
from novel.workflow.lease import LeaseService
from tests import test_rights as original
from tests.test_commission_extract import TASK, answer
from tests.test_dispatch_authority import REQUEST, prompt
from tests.test_gemini_wire import TEMPLATE, sample
from tests.test_lease import Clock

pytestmark = pytest.mark.offline
WHO = Receiver("I01", "google", "global", 0, True, True)


def test_case_T02_cloud_actual_role_schemas_and_materials(tmp_path):
    from ops.story_gateway import standard_roles

    registry = load_registry()
    config_ = config.load_config(TEMPLATE, environ={})
    index, pin = original.bundle(tmp_path / "pack")
    service, ledger = original.reader(tmp_path, (pin,))
    use = replace(
        original.USE,
        mode=Action.COMPARE,
        receiver=replace(WHO, role="L07"),
        reviewer=None,
        purpose="review",
    )
    grant = replace(
        original.grant(index),
        purpose=use.purpose,
        rules=tuple(Rule(action, original.MID, who) for action, who in use.needed()),
    )
    ledger.issue(grant)
    compare = External(service, use, (Selection(grant, original.MID),))
    seen = set()
    for role in standard_roles(WHO):
        key = role.schema.key
        route = primary(key)
        assert role.schema.route == route
        spec = registry.rounds[key]
        local = tuple(
            Block(slot, f"样书第{i}条", RecordRef("项目", "任务", i, 1))
            for i, slot in enumerate(spec.required, 1)
            if not (key.card == "B03" and slot == "操作")
        )
        compiled = compile_prompt(
            REQUEST,
            key,
            local,
            receiver=role.receiver,
            purpose=role.purpose,
            cutoff=0,
            moment=1,
            tools=role.tools,
            external=compare if key.card == "L07" else None,
            output_format=role.schema.output_format,
        )
        wire = compile_request(config_.gateway, compiled, stream=role.stream)
        body = json.loads(wire.body)
        assert route.provider == "google" and route.model in {ARGON, CARBON}
        assert body["systemInstruction"]["parts"][0]["text"] == compiled.system
        assert body["contents"][0]["parts"][0]["text"] == compiled.user
        assert all(block.text in compiled.user for block in local)
        assert ("responseSchema" in body["generationConfig"]) == (route.format == "json_schema")
        assert set(role.tools) <= set(spec.actions)
        assert "tools" not in body
        if role.tools:
            assert key.card == "B03" and all(t in compiled.user for t in role.tools)
        seen.add(key.card)
    assert {"I01", "P01", "P02", "P07", "P08", "W01", "W04", "V01", "V02", "B03", "F05"} <= seen


def test_case_T05_cloud_original_only_for_granted_writer_and_reviewer(tmp_path):
    index, pin = original.bundle(tmp_path / "pack")
    service, ledger = original.reader(tmp_path, (pin,))
    writer, reviewer = (replace(WHO, role=c) for c in ("W04", "W01"))
    use = replace(original.USE, receiver=writer, reviewer=reviewer)
    rules = tuple(
        replace(rule, receiver=writer if rule.receiver == original.WRITER else reviewer)
        if rule.receiver
        else rule
        for rule in original.RULES
    )
    grant = replace(original.grant(index), rules=rules)
    ledger.issue(grant)
    ext = External(service, use, (Selection(grant, original.MID),))
    normal = prompt(writer)
    learned = prompt(writer, external=ext)
    cfg = config.load_config(TEMPLATE, environ={})
    registry = load_registry()
    for call in (normal, learned):
        body = json.loads(compile_request(cfg.gateway, call, stream=True).body)
        system = body["systemInstruction"]["parts"][0]["text"]
        text = body["contents"][0]["parts"][0]["text"]
        assert (registry.cards["L08"].text in system) == (call is learned)
        assert ("灯亮。" in text) == (call is learned)
        assert "小桥外" not in text and "收伞" not in text
    assert learned.user.index("灯亮。") < learned.user.index("【接缝】")
    invalid = replace(ext, use=replace(use, reviewer=original.REVIEW))
    with pytest.raises(ValueError, match="wrong_reviewer"):
        prompt(writer, external=invalid)


def test_case_T10_cloud_book_replay_and_receipt(tmp_path, monkeypatch):
    from ops.story_gateway import assemble, standard_roles

    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    path = tmp_path / "cloud.toml"
    path.write_text(TEMPLATE.read_text().replace("budget_fen = 0", "budget_fen = 1000"))
    cfg = config.load_config(path, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    outline, attachments = tmp_path / "book.txt", tmp_path / "attachments.json"
    outline.write_text(TASK)
    attachments.write_text("[]")
    b = intake.submit(cfg, "cloud", outline, attachments, tmp_path / "out", runtime=rt)["book_id"]
    sent = []

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            envelope = json.loads(raw)
            card = envelope["locator"]["card"]
            body = json.loads(envelope["body"])
            model = primary(RoundKey(card)).model
            assert verified and model in envelope["context"]["url"]
            actual = TASK in body["contents"][0]["parts"][0]["text"]
            assert not actual or card == "I01"
            sent.append((card, actual))
            value = answer(1) if actual else {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            if card == "W01":
                value = {"条目": [{"范围": "件1", "决定": "可发送"}]}
            text = "春雨" if card == "W04" else json.dumps(value, ensure_ascii=False)
            row = sample(text, model=model)
            row["responseId"] = "replay" + str(len(sent))
            return ((b"data: " if card == "W04" else b"") + json.dumps(row).encode(),)

    limits = Limits(50, 2000000, 100, 4000000)
    policy = Policy("replay", "google", limits, limits, global_price(Decimal("7.25")))
    with book_database(cfg, b) as db, catalog_database(cfg) as cat:
        service = LeaseService(db, rt)
        ledger = Ledger(cat, rt)
        meter = Accounting(ledger, (policy,))
        story = assemble(
            cfg, service, Authority(lambda *_: "c" * 64), meter, standard_roles(WHO), replay=Tape()
        )
        assert all(
            p.mode in story._probes
            for key, p in story.profiles.items()
            if isinstance(key, RoundKey) and key.card != "B03"
        )
        for key in ("W01", "P07", "W04", "I01"):
            story.probe(key, send=True)
        extract = Extraction(story.gateway, book_store(cfg, b), WHO, profile=story.profiles["I01"])
        assert extract.schedule() == (1,)
        first = extract.execute(1)
        assert first == extract.execute(1)
        assert sent == [
            ("W01", False),
            ("P07", False),
            ("W04", False),
            ("I01", False),
            ("I01", True),
        ]
        assert ledger.balance(b).held == 0 and ledger.balance(b).settled > 0


def test_case_T04_reserved_cards_to_compiled_cloud_messages():
    """Use the pinned reserve instructions and the common material-slot contract."""
    from pathlib import Path

    profiles = json.loads(Path("tests/fixtures/role-wire.json").read_bytes())
    cards = {
        row["code"]: (row["title"], row["paragraphs"])
        for row in json.loads(Path("prompts/cards.gemini.json").read_bytes())["cards"]
    }
    reserve = {
        "W04": "4A　LOW　text　65536 / 16384",
        "V04": "4A　LOW　text　65536 / 16384",
        "I01": "4A　LOW　json_schema　32768 / 8192",
        "V01": "4A　LOW　json_schema　65536 / 16384",
        "P08": "4A　MEDIUM　json_schema　65536 / 12288",
        "P07": "4C　HIGH　json_schema　98304 / 24576",
        "W01": "4C　MEDIUM　json_schema　65536 / 12288",
    }
    from ops.story_gateway import standard_roles

    cfg = config.load_config(TEMPLATE, environ={})
    for card in ("W04", "P07", "W01", "I01", "V01", "P08", "V04"):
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
        profile = reserve[card]
        model, reasoning, fmt, limits = profile.split("　")
        window, output = map(int, limits.split(" / "))
        gen = body["generationConfig"]
        assert compiled.template.route.window == window and gen["maxOutputTokens"] == output
        assert gen["thinkingConfig"] == {"thinkingLevel": reasoning}
        assert (ARGON if model == "4A" else CARBON) in wire.url
        assert "tools" not in body
        if fmt == "json_schema":
            assert gen["responseSchema"] == json.loads(role.schema.output_format)
        else:
            assert fmt == "text" and gen["responseMimeType"] == "text/plain"
        instructions = cards[card][1]
        if card == "P07":
            instructions = instructions[:2] + instructions[3:]
        system = [*cards["B02" if fmt == "text" else "B01"][1], *instructions]
        slots = profiles[card]["slots"]
        assert body["systemInstruction"] == {"parts": [{"text": "\n".join(system)}]}
        assert body["contents"] == [
            {
                "role": "user",
                "parts": [{"text": "\n".join(f"【{s}】\n书架有七层。" for s in slots)}],
            }
        ]


def test_case_T04_cloud_only_isolated_writer_trial_can_request_medium():
    from novel.gateway.schema import ReplySchema
    from novel.prompts.routes import allows

    cfg = config.load_config(TEMPLATE, environ={})
    local = tuple(
        Block(slot, f"样书第{i}条", RecordRef("项目", "任务", i, 1))
        for i, slot in enumerate(("任务", "叙述", "现场", "接缝"), 1)
    )
    for mode in ("main", "continue", "trial"):
        key = RoundKey("W04", mode)
        base = primary(key)
        assert base.reasoning == "low"
        assert not allows(key, replace(base, model=CARBON))
        assert not allows(key, replace(base, reasoning="high"))
        assert allows(key, replace(base, reasoning="medium")) == (mode == "trial")
    bodies = []
    for thought in ("low", "medium"):
        route = replace(base, reasoning=thought)
        schema = ReplySchema(key, route=route)
        compiled = compile_prompt(
            REQUEST,
            key,
            local,
            receiver=replace(WHO, role="W04"),
            purpose="writer",
            cutoff=0,
            moment=0,
            route=schema.route,
        )
        body = json.loads(compile_request(cfg.gateway, compiled, stream=True).body)
        assert body["generationConfig"].pop("thinkingConfig") == {"thinkingLevel": thought.upper()}
        bodies.append(body)
    assert bodies[0] == bodies[1]
