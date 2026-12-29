"""Task-owned assertions on the default plan. Synthetic materials, no live endpoint."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.bootstrap.transport import transport_for
from novel.core.material import RecordRef
from novel.core.rights import Receiver, Rule, Selection
from novel.core.runtime import Scope
from novel.gateway.providers import compile_request
from novel.gateway.providers.response import parse_response
from novel.gateway.schema import Reply, ReplyError
from novel.prompts import RoundKey, load_registry, routes
from novel.prompts.compile import Block, External, compile_prompt
from novel.prompts.compile.model import canonical
from tests import test_rights as original
from tests.test_dispatch_authority import REQUEST
from tests.test_lease import Clock
from tests.test_provider_response import DONE, event, sse
from tests.transport import Replay, ReplayMismatch

pytestmark = pytest.mark.offline
WHO = Receiver("I01", "deepseek", "cn", 3600, True, True)


def config():
    return load_config(Path(__file__).parents[1] / "config/deepseek.example.toml", environ={})


@pytest.fixture(scope="module")
def roles():
    from ops.story_gateway import standard_roles

    return standard_roles(WHO)


def example(role, tmp_path):
    index, pin = original.bundle(tmp_path / "pack")
    service, ledger = original.reader(tmp_path, (pin,))
    use = replace(
        original.USE,
        receiver=role.receiver,
        reviewer=replace(WHO, role="W01"),
        purpose=role.purpose,
    )
    grant = replace(
        original.grant(index),
        purpose=use.purpose,
        rules=tuple(Rule(action, original.MID, who) for action, who in use.needed()),
    )
    ledger.issue(grant)
    return External(service, use, (Selection(grant, original.MID),), "哪个动作改变了局面？")


def packet(roles, card, mode="main", *, with_example=None):
    key = RoundKey(card, mode)
    (role,) = (r for r in roles if r.schema.key == key and r.external == (with_example is not None))
    blocks = tuple(
        Block(slot, f"样书第{i}条", RecordRef("项目", "任务", i, 1))
        for i, slot in enumerate(load_registry().rounds[key].required, 1)
    )
    compiled = compile_prompt(
        REQUEST,
        key,
        blocks,
        receiver=role.receiver,
        purpose=role.purpose,
        cutoff=0,
        moment=1,
        tools=role.tools,
        external=example(role, with_example) if with_example else None,
        output_format=role.schema.output_format,
    )
    return compiled, role.schema, compile_request(config().gateway, compiled, stream=role.stream)


def test_case_T01_active_templates_and_only_declared_models(active_evidence):
    registry = load_registry()
    seen = set()
    for key, spec in registry.rounds.items():
        source = registry if key.revision == 1 else load_registry(key)
        spec = source.rounds[key]
        if spec.route is None:
            continue
        route = spec.route
        assert routes.primary(key) == route and routes.alternate(key) is None
        assert not routes.allows(key, replace(route, model=routes.ARGON))
        seen.add(route.model)
        active_evidence(source.resolve(key, external=spec.external == "required"))
    assert seen == {routes.FLASH, routes.PRO}
    for card in ("W04", "V04", "P07", "W01"):
        assert routes.primary(RoundKey(card)).model == (
            routes.FLASH if card == "W01" else routes.PRO
        )


@pytest.mark.parametrize(("card", "mode"), [("W04", "main"), ("W04", "continue"), ("P07", "merge")])
def test_case_T02_active_examples_have_scoped_material_and_l08(
    card, mode, tmp_path, roles, active_evidence
):
    plain, _, wire = packet(roles, card, mode)
    active_evidence(plain, wire)
    with_text, _, wire = packet(roles, card, mode, with_example=tmp_path)
    active_evidence(with_text, wire)
    assert "L08" in with_text.template.parts and "L08" not in plain.template.parts
    assert "灯亮。" in with_text.user and "小桥外" not in with_text.user
    assert "灯亮。" not in plain.user
    assert all(
        f"样书第{i}条" in plain.user and f"样书第{i}条" in with_text.user
        for i in range(1, len(load_registry().rounds[plain.template.key].required) + 1)
    )


def test_case_T03_active_repair_keeps_decision_and_needs_fresh_approval(roles, active_evidence):
    first, schema, wire = packet(roles, "W01")
    active_evidence(first, wire)
    answer = '{"条目":[{"范围":"件1","决定":"可发送"}]}'

    def verified(value):
        return value.model_dump() == json.loads(answer)

    repair = schema.receive(first, Reply("```json\n" + answer + "\n```", "stop"), check=verified)
    second = compile_request(config().gateway, repair.prompt, stream=False)
    active_evidence(repair.prompt, second)
    assert second.route.model == routes.FLASH and second.body != wire.body
    assert "B04" in repair.prompt.template.parts
    assert len(second.body) == repair.prompt.usage.input_tokens
    assert json.loads(first.output_format)["示例"] == json.loads(answer)
    assert repair.prompt.system.endswith(
        "\n" + first.template.object_clause + "\n" + first.output_format
    )
    assert json.loads(second.body)["response_format"] == json.loads(wire.body)["response_format"]
    with pytest.raises(ReplyError, match="new_approval_required"):
        repair.receive(Reply(answer, "stop"), approved=first.fingerprint, check=verified)
    assert verified(
        repair.receive(
            Reply(answer, "stop"), approved=repair.prompt.fingerprint, check=verified
        ).value
    )


def test_case_T09_active_sse_match_and_refuse_changed_permission(roles, active_evidence):
    compiled, schema, wire = packet(roles, "W04")
    active_evidence(compiled, wire)
    locator = dict(
        schema=1,
        card="W04",
        mode="main",
        revision=1,
        parent="书",
        chapter=1,
        scene=1,
        branch="原案",
        step=1,
        attempt=1,
    )
    context = dict(
        snapshot=1,
        materials=[],
        permission=1,
        prerequisites=[],
        budget=0,
        retry=0,
        purpose="writer",
        receiver="deepseek",
        viewpoint="当场",
        template=compiled.template.digest,
        cutoff=0,
        moment=1,
        tools=[],
        contract=1,
        url="https://api.deepseek.com/chat/completions",
    )
    # Assemble the reviewed replay independently of the transport and freeze implementation.
    expected = json.dumps(
        dict(
            model=routes.PRO,
            messages=[
                dict(role="system", content=compiled.system),
                dict(role="user", content=compiled.user),
            ],
            thinking=dict(type="disabled"),
            max_tokens=16384,
            stream=True,
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    request = dict(
        locator=locator,
        context=context,
        body=expected,
        body_sha256=sha256(expected.encode()).hexdigest(),
        marks=[],
    )
    usage = dict(
        prompt_tokens=18,
        completion_tokens=10,
        total_tokens=28,
        prompt_cache_hit_tokens=3,
        prompt_cache_miss_tokens=15,
    )
    frames = [sse(event(routes.PRO, "春雨")), sse(event(routes.PRO, "", "stop", usage=usage)), DONE]
    entry = dict(
        name="probe",
        after=[],
        request=request,
        sha256=sha256(canonical(request).encode()).hexdigest(),
        bindings={},
        frames=[f.decode() for f in frames],
        output_marks=[],
        evidence=False,
        fault=None,
    )
    dependencies = dict(
        rules=1, prompts=context["template"], models=routes.PRO, materials="自拟", protocol="text"
    )
    raw = canonical(
        dict(schema=1, reviewed=True, dependencies=dependencies, events=[entry])
    ).encode()
    cfg = config()
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )

    def replay():
        return transport_for(
            cfg, replay=Replay(rt, raw, sha256(raw).hexdigest(), dependencies=dependencies)
        )

    frozen = wire.freeze(locator, context)
    tape = replay()
    result = tape(frozen.data, fingerprint=frozen.fingerprint, verified=True)
    assert result == tuple(frames)
    parsed = parse_response(wire.route, result, stream=True, elapsed_ns=17)
    assert parsed.usage.total_tokens == 28
    assert schema.receive(compiled, parsed.reply, check=lambda s: s == "春雨").value == "春雨"
    tape.finish()
    wrong = wire.freeze(locator, dict(context, permission=2))
    tape = replay()
    with pytest.raises(ReplayMismatch, match="permission"):
        tape(wrong.data, fingerprint=wrong.fingerprint, verified=True)
    assert not tape.receipts()
