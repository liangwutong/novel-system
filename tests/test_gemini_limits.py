"""Gemini budgets and transport modes on the standard business contracts. Offline only."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.bootstrap.config import load_config
from novel.core.material import RecordRef
from novel.core.runtime import Scope
from novel.gateway.profiles.registry import ProfileError
from novel.gateway.providers import compile_request
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, Budget, CompileError, compile_prompt
from ops.story_gateway import standard_roles
from tests.test_gemini_flow import REQUEST, WHO
from tests.test_gemini_wire import TEMPLATE

pytestmark = pytest.mark.offline


@pytest.fixture(scope="module")
def roles():
    return {
        role.schema.key: role
        for role in standard_roles(WHO)
        if not role.external and (role.schema.key.card != "B03" or role.tools)
    }


def build(role, *extra, budget=None):
    key = role.schema.key
    essential = tuple(
        Block(slot, f'场内第{i}项\n"来信"\\雨', RecordRef(REQUEST.book_id, "任务", i, 1))
        for i, slot in enumerate(load_registry().rounds[key].required, 1)
        if slot != "操作"
    )
    return compile_prompt(
        REQUEST,
        key,
        (*essential, *extra),
        receiver=role.receiver,
        purpose=role.purpose,
        cutoff=0,
        moment=1,
        output_format=role.schema.output_format,
        tools=role.tools,
        budget=budget,
    )


def wire_for(compiled, stream):
    cfg = load_config(TEMPLATE, environ={})
    wire = compile_request(cfg.gateway, compiled, stream=stream)
    assert wire.route.provider == "google"
    assert wire.input_bound == compiled.usage.input_tokens == len(wire.body)
    assert compiled.usage.fits
    return wire


def test_case_T02_gemini_trim_whole_optional_paragraph_at_native_boundary(roles):
    role = roles[RoundKey("W04")]
    base = build(role)
    optional = Block("本书原段", "x", RecordRef(REQUEST.book_id, "旧段", 10, 1), trim="old")
    sample = build(role, optional)
    usage = sample.usage
    capacity = usage.window - usage.margin - usage.output
    overhead = (
        len(compile_request(load_config(TEMPLATE, environ={}).gateway, sample, stream=True).body)
        - 1
    )
    edge = replace(optional, text="x" * (capacity - overhead))
    exact = build(role, edge)
    assert edge in exact.manifest
    assert len(wire_for(exact, True).body) == capacity
    more = replace(edge, text=edge.text + "x")
    reduced = build(role, more)
    assert reduced == base
    assert wire_for(reduced, True) == wire_for(base, True)
    with pytest.raises(CompileError, match="split_required") as caught:
        build(role, replace(more, trim="keep"))
    assert caught.value.usage.input_tokens == capacity + 1
    # Recheck the envelope even when presented with out-of-date accounting.
    with pytest.raises(CompileError, match="split_required"):
        compile_request(
            load_config(TEMPLATE, environ={}).gateway,
            replace(exact, user=exact.user + "x"),
            stream=True,
        )


def test_case_T02_gemini_effective_window_and_nonbinding_counter(roles):
    role = roles[RoundKey("W04", "continue")]
    old = Block("本书原段", "雨" * 6000, RecordRef(REQUEST.book_id, "旧段", 10, 1), trim="summary")
    normal = build(role, old)
    wire_for(normal, True)
    assert old in normal.manifest
    for service, effective in ((32000, 50000), (50000, 32000)):
        budget = Budget(service, effective, lambda route, text: len(text))
        short = build(role, old, budget=budget)
        assert short.usage.window == 32000 and short.usage.margin == 3000
        assert short.manifest == build(role).manifest
        wire_for(short, True)


@pytest.mark.parametrize("key", [RoundKey("P07", "merge"), RoundKey("B03", "V03")])
def test_case_T02_gemini_schema_and_tools_in_native_budget(roles, key):
    role = roles[key]
    compiled = build(role)
    wire = wire_for(compiled, False)
    body = json.loads(wire.body)
    assert body["generationConfig"]["responseSchema"] == json.loads(role.schema.output_format)
    assert body["contents"][0]["parts"][0]["text"] == compiled.user
    assert compiled.usage.format > 0
    assert (compiled.usage.tools > 0) == bool(role.tools)
    assert compiled.usage.output == body["generationConfig"]["maxOutputTokens"]
    if role.tools:
        assert all(load_registry().tools[name] in compiled.user for name in role.tools)
        assert "tools" not in body


@pytest.mark.parametrize(
    ("card", "mode", "stream"),
    [
        ("W04", "main", True),
        ("W04", "continue", True),
        ("V04", "main", True),
        ("W01", "main", False),
        ("P07", "main", False),
        ("P07", "merge", False),
        ("V05", "chapter", False),
        ("B03", "V03", False),
    ],
)
def test_case_T04_gemini_round_stream_is_fixed_in_profile_and_wire(roles, card, mode, stream):
    role = roles[RoundKey(card, mode)]
    cfg = load_config(TEMPLATE, environ={})
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    service = SimpleNamespace(book=REQUEST.book_id, runtime=SimpleNamespace(scope=scope))
    profile = role.profile(service, "replay", cfg.gateway.endpoints[0])
    assert profile.stream is stream
    compiled = build(role)
    assert wire_for(compiled, stream).stream is stream
    with pytest.raises(ProfileError):
        replace(profile, stream=not stream)
    with pytest.raises(ValueError, match="stream"):
        compile_request(cfg.gateway, compiled, stream=not stream)


def test_case_T04_gemini_stream_rejected_even_without_story_registration(roles, tmp_path):
    from novel.bootstrap.dispatch import replay_gateway
    from novel.bootstrap.runtime import ReplayPorts, build_runtime
    from novel.gateway.dispatch import Job
    from novel.gateway.dispatch.authority import Authority
    from novel.storage.sqlite import Database
    from novel.workflow.lease import LeaseService
    from tests.test_lease import Clock

    cfg = load_config(TEMPLATE, environ={})
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    clock = Clock()
    runtime_ = build_runtime(cfg, replay=ReplayPorts(scope, clock, clock, clock.hit))

    class NoSend:
        runtime = runtime_

        def __call__(self, *args, **kwargs):
            pytest.fail("prepare must not dispatch")

    with Database(tmp_path / "book.db", subject=cfg.subject, book_id=REQUEST.book_id) as db:
        gw = replay_gateway(
            cfg, LeaseService(db, runtime_), Authority(lambda *_: "c" * 64), replay=NoSend()
        )
        writer = roles[RoundKey("W04")]
        job = Job(
            REQUEST,
            writer.schema,
            build(writer).manifest,
            writer.receiver,
            writer.purpose,
            "沈禾",
            0,
            1,
            reviewer=roles[RoundKey("W01")].receiver,
            stream=True,
        )
        assert gw.prepare(job).wire.stream
        with pytest.raises(ValueError, match="google_stream"):
            gw.prepare(replace(job, stream=False))


def test_case_T04_gemini_probe_and_b04_keep_host_mode_and_native_budget():
    from tests.test_gemini_wire import packet, reply

    cfg = load_config(TEMPLATE, environ={})
    compiled, schema, original = packet("P07")
    assert compiled.purpose == "probe"
    with pytest.raises(ValueError, match="google_stream"):
        compile_request(cfg.gateway, compiled, stream=True)
    fenced = reply('```json\n{"章号":1,"行动":"交账"}\n```')
    fix = schema.receive(compiled, fenced, check=lambda value: value.章号 == 1)
    corrected = wire_for(fix.prompt, False)
    assert corrected.key == original.key and corrected.route == original.route
    assert "B04" in fix.prompt.template.parts and corrected.body != original.body
    with pytest.raises(ValueError, match="google_stream"):
        compile_request(cfg.gateway, fix.prompt, stream=True)
