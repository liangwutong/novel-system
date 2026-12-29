"""Current DeepSeek contracts. Synthetic text, model frames and a local SQLite meter."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from novel.bootstrap.config import load_config
from novel.core.material import RecordRef
from novel.core.rights import Receiver
from novel.gateway.providers import compile_request, matches_messages
from novel.gateway.providers.response import parse_response
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, CompileError, compile_prompt
from novel.prompts.routes import FLASH, PRO, primary
from ops.story_gateway import standard_roles
from tests.test_budget import api as api
from tests.test_budget import book
from tests.test_budget import ledger as ledger
from tests.test_dispatch_authority import REQUEST

pytestmark = pytest.mark.offline


@pytest.fixture(scope="module")
def roles():
    who = Receiver("I01", "deepseek", "cn", 0, False, False)
    return {
        role.schema.key: role
        for role in standard_roles(who)
        if not role.external and (role.schema.key.card != "B03" or role.tools)
    }


@pytest.fixture(scope="module")
def gateway():
    path = Path(__file__).resolve().parents[1] / "config/deepseek.example.toml"
    cfg = load_config(path, environ={})
    assert cfg.gateway.replay and not cfg.gateway.outbound
    return cfg.gateway


def build(role, *extra, key=None, route=None):
    key = key or role.schema.key
    essential = tuple(
        Block(slot, f'船票第{i}项\n"入夜"\\雨', RecordRef(REQUEST.book_id, "任务", i, 1))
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
        route=route,
        output_format=role.schema.output_format,
        tools=role.tools,
    )


def test_case_T02_active_whole_wire_trim_and_recheck(roles, gateway):
    role = roles[RoundKey("W04")]
    base = build(role)
    group = Block("本书原段", "x", RecordRef(REQUEST.book_id, "旧段", 10, 1), trim="old")
    usage = build(role, group).usage
    capacity = usage.window - usage.margin - usage.output
    exact = replace(group, text="x" * (1 + capacity - usage.input_tokens))
    compiled = build(role, exact)
    wire = compile_request(gateway, compiled, stream=True)
    assert len(wire.body) == wire.input_bound == compiled.usage.input_tokens == capacity
    excess = replace(exact, text=exact.text + "x")
    assert build(role, excess) == base
    with pytest.raises(CompileError, match="split_required"):
        build(role, replace(excess, trim="keep"))
    with pytest.raises(CompileError, match="split_required"):
        compile_request(gateway, replace(compiled, user=compiled.user + "x"), stream=True)


@pytest.mark.parametrize(
    ("key", "model", "reasoning", "stream"),
    [
        (RoundKey("W04"), PRO, "off", True),
        (RoundKey("W04", "continue"), PRO, "off", True),
        (RoundKey("V04"), PRO, "off", True),
        (RoundKey("W01"), FLASH, "high", False),
        (RoundKey("I01"), FLASH, "low", False),
        (RoundKey("L04"), PRO, "high", False),
        (RoundKey("P08"), PRO, "high", False),
        (RoundKey("V01"), PRO, "high", False),
        (RoundKey("V01", "scene"), PRO, "high", False),
        (RoundKey("V01", "merge"), PRO, "high", False),
        (RoundKey("P07", "merge"), PRO, "high", False),
        (RoundKey("B03", "V03"), FLASH, "low", False),
        (RoundKey("V05", "chapter"), FLASH, "off", False),
    ],
)
def test_case_T04_active_wire(roles, gateway, key, model, reasoning, stream, active_evidence):
    role = roles[key]
    c = build(role)
    wire = compile_request(gateway, c, stream=stream)
    active_evidence(c, wire)
    assert wire.url == "https://api.deepseek.com/chat/completions" and role.stream is stream
    assert len(wire.body) == wire.input_bound == c.usage.input_tokens
    expected = {
        "model": model,
        "messages": [{"role": "system", "content": c.system}, {"role": "user", "content": c.user}],
        "thinking": {"type": "disabled" if reasoning == "off" else "enabled"},
        "max_tokens": c.usage.output,
        "stream": stream,
    }
    if reasoning != "off":
        expected["reasoning_effort"] = reasoning
    if role.schema.output_format:
        assert c.system.endswith("\n" + c.template.object_clause + "\n" + role.schema.output_format)
        expected["response_format"] = {"type": "json_object"}
    if key.card == "W01":
        assert json.loads(c.output_format)["示例"] == {"条目": [{"范围": "件1", "决定": "可发送"}]}
    assert all(tool in c.user for tool in role.tools)
    assert json.loads(wire.body) == expected and matches_messages(wire, c)
    altered = replace(wire, body=json.dumps(expected | {"model": "deepseek-v4-flash"}).encode())
    assert not matches_messages(altered, c)
    with pytest.raises(ValueError, match="stream"):
        compile_request(gateway, c, stream=not stream)


def test_case_T04_active_trial_high_does_not_switch_writer(roles, gateway):
    key = RoundKey("W04", "trial")
    role = roles[RoundKey("W04")]
    route = replace(primary(key), reasoning="high")
    c = build(role, key=key, route=route)
    body = json.loads(compile_request(gateway, c, stream=True).body)
    assert body["model"] == PRO and body["reasoning_effort"] == "high"
    with pytest.raises(ValueError, match="stream"):
        compile_request(gateway, c, stream=False)
    with pytest.raises(ValueError, match="route"):
        build(role, route=route)


USAGE = dict(
    prompt_tokens=100,
    completion_tokens=80,
    total_tokens=180,
    prompt_cache_hit_tokens=20,
    prompt_cache_miss_tokens=80,
    completion_tokens_details={"reasoning_tokens": 60},
)


def frame(model, **fields):
    return json.dumps(dict(id="replay", model=model, system_fingerprint="fp_01") | fields).encode()


def sample(model, usage=USAGE):
    route = primary(RoundKey("P07" if model == PRO else "W01"))
    data = frame(
        model,
        choices=[
            dict(message=dict(content="回放", reasoning_content="屏蔽正文"), finish_reason="stop")
        ],
        usage=usage,
    )
    result = parse_response(route, [data], stream=False, elapsed_ns=1)
    assert "屏蔽正文" not in repr(result)
    return result


def test_case_T04_active_stream_final_meter_and_drift():
    route = primary(RoundKey("W04"))

    def event(content, end=None, **fields):
        return b"data: " + frame(
            PRO, choices=[dict(delta={"content": content}, finish_reason=end)], **fields
        )

    done = b"data: [DONE]"
    meter = USAGE | {"completion_tokens_details": {"reasoning_tokens": 0}}
    first, last = event("开船了。"), event("", "stop", usage=meter)

    def read(*rows):
        return parse_response(route, rows, stream=True, elapsed_ns=1)

    result = read(b": keepalive", first, last, done)
    assert result.status == "ok" and result.reply.content == "开船了。"
    assert result.system_fingerprint == "fp_01" and result.usage.cached_tokens == 20
    assert read(first, last).status == "interrupted"
    assert read(first, event("", "length", usage=meter), done).status == "truncated"
    assert read(first, event("", "stop", usage=USAGE), done).status == "unexpected_reasoning"
    assert (
        read(first, event("", "stop", usage=meter, system_fingerprint="fp_02"), done).status
        == "invalid_response"
    )
    assert read(first, event("尾行", "stop", usage=meter), done).status == "invalid_response"
    assert read(first, last.replace(PRO.encode(), FLASH.encode()), done).status == "wrong_model"
    assert read(first, event("", "stop"), done).status == "missing_usage"


@pytest.mark.parametrize("model", [FLASH, PRO])
def test_case_T04_active_require_full_meter(model):
    ok = sample(model)
    assert ok.status == "ok" and ok.reply.content == "回放" and ok.usage.reasoning_tokens == 60
    assert sample(model, USAGE | {"prompt_cache_miss_tokens": 81}).status == "invalid_usage"
    for key in ("total_tokens", "prompt_cache_miss_tokens", "prompt_cache_hit_tokens"):
        result = sample(model, {k: v for k, v in USAGE.items() if k != key})
        assert result.status == "missing_usage"


def accounting(api, meter):
    cap = api.Limits(20, 120000, 100, 200000)
    return api.Accounting(
        meter,
        tuple(
            api.deepseek_policy(model, cap, cap, holidays={date(2026, 12, 15): False})
            for model in (FLASH, PRO)
        ),
    )


def test_case_T07_active_exact_model_or_no_rate(api, ledger, roles, gateway, active_evidence):
    _, meter = ledger
    account = accounting(api, meter)
    compiled = build(roles[RoundKey("W04")])
    wire = compile_request(gateway, compiled, stream=True)
    active_evidence(compiled, wire)
    pro = wire.route
    flash, other = account.policies
    assert account.policy_for(pro) is other
    real_wire_cost = other.price.estimate(wire.input_bound, pro.max_output)
    job = SimpleNamespace(request=REQUEST, optional=False, attempt=1, step=1)
    packet = SimpleNamespace(wire=wire, frozen=SimpleNamespace(fingerprint="a" * 64))
    with pytest.raises(api.BudgetError, match="budget_exhausted"):
        account.admit(job, packet, 1, meter.runtime)
    account.admit(job, packet, 100, meter.runtime)
    assert meter.balance(REQUEST.book_id) == api.Balance(real_wire_cost, 0)

    # These are just replay tariffs. Neither can satisfy a real-space grant check.
    runtime = replace(meter.runtime, scope=replace(meter.runtime.scope, space="live"))
    guarded = replace(account, ledger=api.Ledger(meter.db, runtime))
    for target in (wire, compile_request(gateway, build(roles[RoundKey("W01")]), stream=False)):
        with pytest.raises(api.BudgetError, match="flash_tariff"):
            guarded.admit(job, SimpleNamespace(wire=target), 100, runtime)
    assert account.policy_for(primary(RoundKey("W01"))) is flash
    legacy = api.flash_policy(flash.service, flash.local)
    for policies in ((flash,), (legacy,), (other, other)):
        with pytest.raises(api.BudgetError, match="missing_profile"):
            replace(account, policies=policies).policy_for(pro)
    with pytest.raises(api.BudgetError):
        api.deepseek_policy("deepseek-v4-flash", flash.service, flash.local)
    with pytest.raises(api.BudgetError, match="missing_profile"):
        replace(account, policies=(legacy,)).policy_for(primary(RoundKey("W01")))


def test_case_T07_active_peak_hold_and_model_settlement(api, ledger):
    clock, meter = ledger
    clock.seconds = 3600
    account = accounting(api, meter)
    for idx, (card, model, peak) in enumerate([("W01", FLASH, 800800), ("P07", PRO, 2886000)]):
        route = primary(RoundKey(card))
        req = SimpleNamespace(book_id="A", task_id=1, request_id=str(idx), run_id="run")
        job = SimpleNamespace(request=req, optional=False, attempt=1, step=1)
        packet = SimpleNamespace(
            wire=SimpleNamespace(key=RoundKey(card), route=route, input_bound=600),
            frozen=SimpleNamespace(fingerprint=str(idx) * 64),
        )
        order = account.admit(job, packet, 100, meter.runtime)
        assert meter.balance("A").held == api.deepseek_estimate(model, 600, route.max_output)[1]
        assert api.deepseek_estimate(model, 100, 80, cached=20) == (peak // 2, peak)
        assert meter.settle(order, sample(model).usage) == peak
    assert meter.balance("A") == api.Balance(0, 800800 + 2886000)


def test_case_T07_active_pro_unknown_cost_survives_restart(api, ledger):
    clock, meter = ledger
    policy = accounting(api, meter).policy_for(primary(RoundKey("P07")))
    req = book(api)
    clock.seconds = 3599
    meter.reserve(policy, req)
    clock.seconds = 3600
    assert meter.settle(req, sample(PRO).usage) is None
    reopened = api.Ledger(meter.db, meter.runtime)
    assert reopened.balance("A") == api.Balance(600 * 9000 + 400 * 27000, 0)
    assert reopened.settle(req, sample(PRO).usage, period="off_peak") == 1443000
    assert reopened.balance("A") == api.Balance(0, 1443000)


def test_case_T07_active_study_project_peak_and_no_cache_without_grants(api):
    from ops.study_cost import DeepSeekAttempt, estimate_deepseek

    hit = sample(FLASH).usage
    one = DeepSeekAttempt("a", FLASH, "L01", "characters", replace(hit, reasoning_tokens=None))
    rows = [
        one,
        replace(one, call_id="b", retry=True),
        DeepSeekAttempt("c", PRO, "L02", "volumes", sample(PRO).usage),
        DeepSeekAttempt("d", FLASH, "L03", "characters", hit),
    ]
    counts = {
        "sampled": {"characters": 500, "volumes": 2},
        "target": {"characters": 1000, "volumes": 1},
    }
    report = estimate_deepseek(rows, **counts)
    assert report["estimate_only"] and "fits" not in report and "available" not in report
    assert report["models"][FLASH]["peak"] == 3 * 800800
    assert report["models"][PRO]["peak"] == 2886000
    projection = report["projected"]
    assert projection["peak"] == 6 * 800800 + 1443000
    assert projection["off_peak"] * 2 == projection["peak"] < projection["peak_no_cache"]
    assert projection["retries"] == 2 and projection["reasoning_tokens"] is None
    for wrong in (one, replace(one, call_id="x", model=PRO), replace(one, call_id="x", usage=None)):
        with pytest.raises(api.BudgetError):
            estimate_deepseek([*rows, wrong], **counts)
    with pytest.raises(api.BudgetError, match="study_missing_unit"):
        estimate_deepseek(rows, sampled=counts["sampled"], target={"crossings": 1})
