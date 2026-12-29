"""Native Gemini Cloud wire vectors. No credentials, HTTP or model dispatch."""

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from novel.bootstrap.config import ConfigError, load_config
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.approval.document import Verdicts
from novel.gateway.budget.gemini import global_price
from novel.gateway.profiles.probes import GOOGLE_P07, GOOGLE_W01, W04_BLOCKS, ChapterProbe
from novel.gateway.providers import compile_request, matches_messages
from novel.gateway.providers.response import Usage, parse_response
from novel.gateway.schema import ReplyError, ReplySchema
from novel.prompts import RoundKey
from novel.prompts.compile import Block, compile_prompt
from novel.prompts.routes import ARGON, CARBON, primary

pytestmark = pytest.mark.offline
ENDPOINT = "https://aiplatform.googleapis.com/v1/projects/novel-replay/locations/global/publishers/google/models"
TEMPLATE = Path(__file__).parents[1] / "config/gemini.example.toml"


def packet(card):
    key = RoundKey(card)
    slots, model = {
        "W04": (W04_BLOCKS, None),
        "P07": (GOOGLE_P07, ChapterProbe),
        "W01": (GOOGLE_W01, Verdicts),
    }[card]
    schema = ReplySchema(key, model)
    req = Request("样书", "回放", 1, card, Versions("样书", "s1", 1, 0, 1, 1, 1, 1, 1), {})
    compiled = compile_prompt(
        req,
        key,
        tuple(
            Block(slot, value, RecordRef("样书", "自拟", i, 1))
            for i, (slot, value) in enumerate(slots, 1)
        ),
        receiver=Receiver(card, "google", "global", 0, True, True),
        purpose="probe",
        cutoff=0,
        moment=0,
        output_format=schema.output_format,
    )
    cfg = load_config(TEMPLATE, environ={})
    assert cfg.gateway.replay and not cfg.gateway.outbound
    assert cfg.gateway.endpoints[0].credential_ref is None and cfg.budget_fen == 0
    return compiled, schema, compile_request(cfg.gateway, compiled, stream=card == "W04")


@pytest.mark.parametrize("card", ["W04", "P07", "W01"])
def test_case_T04_google_native_cloud_wire_and_projection(card):
    c, schema, wire = packet(card)
    assert wire.route.model == (ARGON if card == "W04" else CARBON)
    method = "streamGenerateContent?alt=sse" if card == "W04" else "generateContent"
    assert wire.url == f"{ENDPOINT}/{wire.route.model}:{method}"
    body = json.loads(wire.body)
    assert set(body) == {"systemInstruction", "contents", "generationConfig"}
    assert body["contents"] == [{"role": "user", "parts": [{"text": c.user}]}]
    assert matches_messages(wire, c)
    assert not matches_messages(
        replace(wire, body=wire.body.replace(b"thinkingLevel", b"extraField")), c
    )
    assert not matches_messages(wire, replace(c, user="额外内容"))
    gen = body["generationConfig"]
    assert gen["thinkingConfig"] == {"thinkingLevel": wire.route.reasoning.upper()}
    assert gen["maxOutputTokens"] == wire.route.max_output
    assert not ({"temperature", "topP", "topK", "thinkingBudget"} & gen.keys())
    if card == "W04":
        assert "responseSchema" not in gen
        assert gen["thinkingConfig"] == {"thinkingLevel": "LOW"}
        assert gen["responseMimeType"] == "text/plain"
        return
    assert gen["responseMimeType"] == "application/json"
    shape = gen["responseSchema"]
    assert shape["type"] == "OBJECT" and shape["propertyOrdering"] == list(shape["properties"])
    assert "additionalProperties" not in str(shape) and "const" not in str(shape)
    assert schema.output_format not in c.system
    if card == "P07":
        assert shape["required"] == ["章号", "行动"]
        with pytest.raises(ReplyError, match="extra_field"):
            schema.receive(
                c, reply('{"章号":1,"行动":"核账","附件":"未经允许"}'), check=lambda _: True
            )
    else:
        assert all(m in str(shape) for m in ("可发送", "需改写", "需补证"))
        data = '{"条目":[{"范围":"件1","决定":"可发送"}]}'
        assert schema.receive(c, reply(data), check=lambda _: True).value.条目[0].范围 == "件1"


@pytest.mark.parametrize(
    "url",
    [
        "https://generativelanguage.googleapis.com/v1beta",
        ENDPOINT + "/../models",
        ENDPOINT + "?key=bad",
        ENDPOINT.replace("googleapis.com", "googleapis.com.example"),
    ],
)
def test_case_T04_google_requires_pinned_project_and_cloud_path(tmp_path, url):
    profile = tmp_path / "bad.toml"
    profile.write_text(TEMPLATE.read_text().replace(ENDPOINT, url))
    with pytest.raises(ConfigError):
        load_config(profile, environ={})


def test_case_T04_google_replay_cannot_inherit_live_identity():
    cfg = load_config(TEMPLATE, environ={})
    for space in ("live", "production"):
        with pytest.raises(ValueError, match="google_replay_only"):
            replace(cfg, _identity=(space, cfg._identity[1]))


def reply(text):
    from novel.gateway.schema import Reply

    return Reply(text, "stop")


def sample(text="春雨", *, model=ARGON, finish="STOP", meter=True):
    row = {
        "responseId": "r1",
        "modelVersion": model,
        "candidates": [{"index": 0, "content": {"role": "model", "parts": [{"text": text}]}}],
    }
    if finish:
        row["candidates"][0]["finishReason"] = finish
    if meter:
        row["usageMetadata"] = {
            "promptTokenCount": 18,
            "cachedContentTokenCount": 3,
            "candidatesTokenCount": 4,
            "thoughtsTokenCount": 6,
            "totalTokenCount": 28,
        }
    return row


def parse(*rows, stream=False):
    frames = tuple(
        (b"data: " if stream else b"") + json.dumps(r, ensure_ascii=False).encode() for r in rows
    )
    return parse_response(primary(RoundKey("W04")), frames, stream=stream, elapsed_ns=17)


def test_case_T04_gemini_sse_only_last_usage_and_no_thoughts_or_signatures():
    first = sample("春", finish=None)
    first["candidates"][0]["content"]["parts"].insert(
        0, {"thought": True, "text": "排除", "thoughtSignature": "discard"}
    )
    first["usageMetadata"].update(totalTokenCount=26, candidatesTokenCount=2)
    result = parse(first, sample("雨"), stream=True)
    assert result.status == "ok" and result.reply.content == "春雨"
    assert result.usage == Usage(18, 10, 28, 3, None, 15, 6)
    assert result.model == ARGON and result.request_id == "r1"
    end = sample("雨", meter=False)
    assert parse(first, end, stream=True).status == "missing_usage"
    assert parse(first, stream=True).status == "interrupted"
    assert parse(first, stream=True).usage is None
    assert parse(first, stream=True).reply.content == "春"
    assert parse(first, stream=True).reply.finish_reason == "interrupted"
    assert parse(sample("春", finish="MAX_TOKENS")).reply.finish_reason == "length"
    assert parse(first, dict(end, responseId="r2"), stream=True).status == "wrong_request"
    assert parse(first, sample(model=CARBON), stream=True).status == "wrong_model"
    assert parse(sample(), sample(), stream=True).status == "invalid_response"


@pytest.mark.parametrize(
    "method", ["MAX_TOKENS", "SAFETY", "RECITATION", "MALFORMED_FUNCTION_CALL", "OTHER"]
)
def test_case_T04_gemini_refusal_truncation_and_no_blind_continuation(method):
    row = sample("", finish=method)
    row["candidates"][0].pop("content")
    row["usageMetadata"].update(totalTokenCount=24, candidatesTokenCount=0)
    result = parse(row)
    assert result.status == {
        "MAX_TOKENS": "truncated",
        "SAFETY": "refusal",
        "RECITATION": "refusal",
    }.get(method, "unfinished")
    assert result.usage.completion_tokens == 6
    assert (
        parse(dict(row, candidates=[], promptFeedback={"blockReason": "SAFETY"})).status
        == "refusal"
    )


def test_case_T04_gemini_rejects_unsupported_tools_unproven_model_and_bad_usage():
    for model in ("", None, CARBON, ARGON + "-other"):
        r = parse(sample(model=model))
        assert r.status == "wrong_model" and r.reply is None and r.usage is None
    row = sample()
    row["candidates"][0]["content"]["parts"] = [{"functionCall": {"name": "not_enabled"}}]
    assert parse(row).status == "unexpected_tool"
    assert parse(sample(meter=False)).status == "missing_usage"
    for field, value in (
        ("promptTokenCount", 1),
        ("thoughtsTokenCount", -1),
        ("cachedContentTokenCount", 19),
        ("totalTokenCount", 27),
        ("toolUsePromptTokenCount", 3),
    ):
        row = sample()
        row["usageMetadata"][field] = value
        assert parse(row).status == "invalid_usage"


def test_case_T07_gemini_budget_counts_cache_subsets_and_thoughts_once():
    usage = parse(sample()).usage
    price = global_price(Decimal("7.25"))
    assert price.cost(usage) == 15 * 29000 + 3 * 1450 + 10 * 145000
    assert price.estimate(18, 12) == 18 * 29000 + 12 * 145000
    assert price.cost(None) is None
    with pytest.raises(ValueError):
        global_price(Decimal("0"))


@pytest.mark.parametrize("card", ("P07", "W01", "W04"))
def test_case_T10_cloud_frozen_packet_replay_and_meter_binding(tmp_path, card):
    """A real local lease, authority pins, catalog and capability. The meter is synthetic."""
    from hashlib import sha256

    from novel.bootstrap.dispatch import replay_gateway
    from novel.bootstrap.runtime import ReplayPorts, build_runtime
    from novel.core.runtime import LogicalKey, Scope
    from novel.gateway.budget import Accounting, Ledger, Limits, Policy
    from novel.gateway.dispatch import Job
    from novel.gateway.dispatch.authority import Authority
    from novel.gateway.profiles.registry import Profile, ProfileError, Registry
    from novel.storage.commit import Change, Committer
    from novel.storage.sqlite import Database
    from novel.workflow import graph
    from novel.workflow.lease import LeaseService
    from tests.test_lease import Clock

    account, pin = "replay", "c" * 64
    path = tmp_path / "meter.toml"
    path.write_text(TEMPLATE.read_text().replace("budget_fen = 0", "budget_fen = 1000"))
    cfg = load_config(path, environ={})
    clock = Clock()
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    rt = build_runtime(cfg, replay=ReplayPorts(scope, clock, clock, clock.hit))
    c, schema, wire = packet(card)
    lines, answer = {
        "P07": (GOOGLE_P07, '{"章号":1,"行动":"沈禾亲手将原账册交给许川。"}'),
        "W01": (GOOGLE_W01, '{"条目":[{"范围":"件1","决定":"可发送"}]}'),
        "W04": (W04_BLOCKS, "春雨"),
    }[card]
    book, run = "cloud_replay", "probe"
    origin = Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0)
    snap = Versions(book, run, 1, 0, 1, 1, 1, 1, 1)
    source = RecordRef(book, "自拟", 1, 1)
    model = wire.route.model
    profile = Profile(
        scope,
        book,
        wire.key,
        wire.route,
        c.receiver,
        ENDPOINT,
        account,
        "probe",
        c.template.digest,
        sha256(schema.output_format.encode()).hexdigest(),
        model,
        stream=wire.stream,
    )
    assert not json.loads(profile.body)["announced"]["snapshot"]
    with pytest.raises(ProfileError):
        replace(profile, version=CARBON if model == ARGON else ARGON)
    with pytest.raises(ProfileError):
        replace(profile, endpoint="https://example.com")
    blocks = tuple(Block(k, v, source) for k, v in lines)
    job = Job(
        Request(book, run, 1, "send", snap, {}),
        schema,
        blocks,
        c.receiver,
        "probe",
        "当场",
        0,
        0,
        profile=profile,
        stream=wire.stream,
    )

    def create(conn, _):
        graph.create(conn, book, run, run)
        graph.add(conn, book, run, (graph.Task(1, "check", "probe", "自拟", card),))
        return Change(snap, (source,), successors=(1,))

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            envelope = json.loads(raw)
            assert verified and envelope["context"]["url"] == wire.url
            assert envelope["body"].encode() == wire.body
            assert ledger.balance(book).held > 0
            return (
                (b"data: " if wire.stream else b"")
                + json.dumps(sample(answer, model=model)).encode(),
            )

    limits = Limits(10, 500000, 100, 1000000)
    rate = global_price(Decimal("7.25"))
    with (
        Database(tmp_path / "book.db", subject=cfg.subject, book_id=book) as db,
        Database(tmp_path / "catalog.db", subject=cfg.subject) as catalog,
    ):
        ledger = Ledger(catalog, rt)
        service = LeaseService(db, rt)
        registry = Registry(service)
        meter = Accounting(ledger, (Policy(account, "google", limits, limits, rate),))
        gw = replay_gateway(
            cfg,
            service,
            Authority(lambda *_: pin),
            replay=Tape(),
            registry=registry,
            accounting=meter,
        )
        Committer(db, rt).accept(
            Request(book, run, 1, "setup", origin, {}), reserved_book=book, write=create
        )
        registry.freeze(profile, 1)
        approved = gw.prepare(job)
        lease = service.claim(
            1, "test", LogicalKey("probe.task", "probe", "root", "probe", "main", 1)
        )
        result = gw.dispatch(
            job,
            lease,
            expected=approved.frozen.fingerprint,
            check=lambda v: v == answer if card == "W04" else v.model_dump() == json.loads(answer),
            write=lambda conn, v, *_: Change(v, (RecordRef(book, "探测", 1, 1),)),
        )
        cap = registry.issue(profile, approved, result)
        assert cap.mode == profile.mode
        assert ledger.balance(book).settled == rate.cost(parse(sample()).usage)
        assert ledger.balance(book).held == 0
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id=book) as restored:
        registry = Registry(LeaseService(restored, rt))
        role = replace(profile, purpose={"W04": "writer", "W01": "review", "P07": "planning"}[card])
        with pytest.raises(ProfileError, match="unbound_profile"):
            registry.require(role, 1)
        registry.freeze(role, 1, authorization=pin)
        assert registry.require(role, 1) == cap
        registry.invalidate(profile, "drift")
        with pytest.raises(ProfileError, match="profile_paused"):
            registry.require(role, 1)


def test_case_T08_google_review_and_comparison_use_only_assigned_routes():
    from novel.gateway.profiles.migration import comparison, review_plan
    from novel.gateway.profiles.registry import ProfileError

    assert comparison("google", "google", "google")
    assert not comparison("qwen", "kimi", "deepseek")
    for card in ("W01", "V02"):
        key = RoundKey(card)
        assert review_plan(key, "google", {"google"}) == (primary(key), None)
        with pytest.raises(ProfileError, match="no_independent_review"):
            review_plan(key, "google", {"deepseek"})


def test_case_T10_cloud_shared_modes_have_valid_synthetic_probes():
    from hashlib import sha256

    from novel.core.runtime import Scope
    from novel.gateway.dispatch import Job
    from novel.gateway.profiles.probes import synthetic
    from novel.gateway.profiles.registry import Profile, _answer
    from novel.gateway.profiles.story import GOOGLE_CASES
    from novel.prompts import load_registry

    cfg = load_config(TEMPLATE, environ={})
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    book, run = "b" + "4" * 32, "T10_" + "a" * 64
    snap = Versions(book, run, 1, 0, 1, 1, 1, 1, 1)
    for (key, tools), (lines, model) in GOOGLE_CASES.items():
        schema = ReplySchema(key, model)
        receiver = Receiver(key.card, "google", "global", 0, False, False)
        profile = Profile(
            scope,
            book,
            key,
            primary(key),
            receiver,
            ENDPOINT,
            "replay",
            "probe",
            load_registry(key).resolve(key).digest,
            sha256(schema.output_format.encode()).hexdigest(),
            primary(key).model,
            tools=tools,
        )
        req = Request(book, run, 1, run, snap, {"mode": profile.mode})
        blocks = tuple(
            Block(k, v, RecordRef(book, "自拟", i, 1)) for i, (k, v) in enumerate(lines, 1)
        )
        job = Job(
            req, schema, blocks, receiver, "probe", "当场", 0, 0, profile=profile, tools=tools
        )
        assert synthetic(job)
        assert not synthetic(
            replace(job, blocks=(*blocks[:-1], replace(blocks[-1], text="不相干的内容")))
        )
        assert not synthetic(replace(job, request=replace(req, payload={})))
        c = compile_prompt(
            req,
            key,
            blocks,
            receiver=receiver,
            purpose="probe",
            cutoff=0,
            moment=0,
            output_format=schema.output_format,
            tools=tools,
        )
        wire = compile_request(cfg.gateway, c, stream=False)
        assert matches_messages(wire, c)
        assert _answer(key, '{"章号":1,"行动":"沈禾亲手将原账册交给许川。"}', book)
        assert not _answer(key, '{"章号":2,"行动":"走过桥。"}', book)


def test_case_G11_google_uses_authorized_prefix_and_native_body_only(tmp_path, monkeypatch):
    from novel.core.rights import Action, Rule, Selection, Use, Window
    from novel.library.prefix.protocol import First
    from novel.prompts.compile import External
    from tests import test_rights as originals

    key = RoundKey("L06", "stop")
    schema = ReplySchema(key, First)
    who = Receiver("L06", "google", "global", 60, True, False)
    use = Use(originals.ACTOR, "项目", "summary", Action.DISPLAY, who)
    cfg = load_config(TEMPLATE, environ={})
    row = Versions("项目", "prefix", 1, 0, 1, 1, 1, 1, 1)
    req = Request("项目", "L05", 1, "prefix", row, {})
    blocks = tuple(
        Block(k, v, RecordRef("项目", "停读", 1, i), "anonymous")
        for i, (k, v) in enumerate(
            (("问题", "他看到了什么？"), ("已读范围", "第一句。"), ("未解处", "来意不明。")), 1
        )
    )
    rows = []
    for suffix in ("转身走了。", "他却在等人。"):
        base = tmp_path / suffix
        base.mkdir()
        monkeypatch.setattr(
            originals, "TEXT", f"门没开。{suffix}\r\n灯亮。\n甲停步。\n乙回头。\n收伞。"
        )
        catalog, pin = originals.bundle(base / "pack")
        reader, ledger = originals.reader(base, (pin,))
        window = Window(1, 0, 1, len("门没开。"))
        grant = replace(
            originals.grant(catalog),
            purpose=use.purpose,
            rules=tuple(Rule(act, window, receiver) for act, receiver in use.needed()),
        )
        ledger.issue(grant)
        ext = External(reader, use, (Selection(grant, window),))
        clean = compile_prompt(
            req,
            key,
            blocks,
            receiver=who,
            purpose=use.purpose,
            cutoff=0,
            moment=0,
            external=ext,
            output_format=schema.output_format,
        )
        wire = compile_request(cfg.gateway, clean, stream=False)
        assert matches_messages(wire, clean)
        assert "门没开。" in wire.body.decode() and suffix not in wire.body.decode()
        rows.append(wire.body)
    assert rows[0] == rows[1]
