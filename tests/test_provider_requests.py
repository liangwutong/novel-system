"""T04. Freeze actual request bytes, separate the replay envelope and service data."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from novel.bootstrap.config import load_config
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, compile_prompt
from tests.test_t02_rights import api as api
from tests.test_t02_rights import examples as examples

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]


class Finding(StrictModel):
    证词: str
    人物: str


@pytest.fixture
def endpoints(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        'kimi="https://api.moonshot.cn/v1"\n'
        'qwen="https://dashscope.aliyuncs.com/compatible-mode/v1"\n'
        'deepseek="https://api.deepseek.com"\n'
    )
    path = tmp_path / "replay.toml"
    path.write_text('space="replay"')
    return load_config(path, base=base, environ={}).gateway


def example(card, mode="main", external=None):
    key = RoundKey(card, mode)
    role = load_registry().rounds[key]
    req = Request("本书", "标识", 1, "首案", Versions("本书", "快照", 1, 0, 1, 1, 1, 1, 1), {})
    schema = ReplySchema(key, None if role.kind == "text" else Finding)
    return compile_prompt(
        req,
        key,
        tuple(
            Block(s, "明天\r\n【渡口】", RecordRef("本书", "场景", i, 1))
            for i, s in enumerate(role.required, 1)
        ),
        receiver=Receiver(card, role.route.provider, "cn", 0, False, False),
        purpose="读例" if external else "核对",
        external=external,
        cutoff=0,
        moment=0,
        output_format=schema.output_format,
    )


@pytest.mark.parametrize(
    "card,illegal",
    [
        (
            "W04",
            {
                "enable_thinking": True,
                "max_tokens": 16000,
                "thinking": {},
                "tools": [],
                "response_format": {},
            },
        ),
        ("P05", {"thinking": {}, "max_tokens": 16000}),
        (
            "V02",
            {
                "enable_thinking": True,
                "max_completion_tokens": 8000,
                "stream_options": {"include_usage": True},
            },
        ),
    ],
)
def test_case_T04_reject_other_protocol_fields_before_transport(
    endpoints, card, illegal, monkeypatch
):
    from novel.gateway.providers import compile_request

    monkeypatch.setenv("MOONSHOT_API_KEY", "fake-key-marker")
    compiled = example(card)
    wire = compile_request(endpoints, compiled, stream=True)
    body = json.loads(wire.body)
    assert body["messages"] == [
        {"role": "system", "content": compiled.system},
        {"role": "user", "content": compiled.user},
    ]
    assert "明天\r\n【渡口】" in body["messages"][1]["content"]
    assert "明天" not in repr(wire) and b"fake-key-marker" not in wire.body
    assert not ({"temperature", "top_p", "tools", "tool_choice", "thinking_budget"} & body.keys())
    if card == "P05":
        assert body["enable_thinking"] is True and body["reasoning_effort"] == "high"
        assert body["stream_options"] == {"include_usage": True}
        assert wire.body.index("证词".encode()) < wire.body.index("人物".encode())
    if card == "V02":
        assert body["response_format"] == {"type": "json_object"}
        assert compiled.system.endswith(compiled.output_format)
    wire.verify_body(wire.body)
    for name, value in (illegal | {"temperature": 0.1, "messages": [], "model": "wrong"}).items():
        assert body.get(name) != value
        changed = json.dumps(
            body | {name: value}, ensure_ascii=False, separators=(",", ":")
        ).encode()
        with pytest.raises(ValueError, match="body_changed"):
            wire.verify_body(changed)


def test_case_T04_route_format_and_exact_budget(endpoints, examples):
    from novel.gateway.providers import compile_request

    base = example("P05")
    with pytest.raises(ValueError, match="missing_endpoint"):
        compile_request(replace(endpoints, endpoints=()), base, stream=False)
    with pytest.raises(ValueError, match="route"):
        compile_request(
            endpoints,
            replace(base, template=replace(base.template, route=example("V02").template.route)),
            stream=False,
        )
    with pytest.raises(ValueError, match="format"):
        compile_request(endpoints, replace(base, output_format=""), stream=False)
    with pytest.raises(ValueError, match="stream"):
        compile_request(endpoints, base, stream=1)
    limit = base.usage.input_tokens + base.usage.output + base.usage.margin
    with pytest.raises(ValueError, match="split_required"):
        compile_request(
            endpoints, replace(base, usage=replace(base.usage, window=limit)), stream=True
        )
    issue, _ = examples
    external, _ = issue(Receiver("P01", "kimi", "cn", 0, False, False))
    alt = compile_request(endpoints, example("P01", "alternate", external), stream=False)
    assert alt.route.provider == "kimi" and json.loads(alt.body)["max_completion_tokens"] == 32000


def test_case_T04_freeze_locator_separates_remote_and_internal_data(endpoints):
    from novel.gateway.providers import compile_request

    wire = compile_request(endpoints, example("W04"), stream=False)
    locator = dict(
        schema=1,
        card="W04",
        mode="main",
        revision=1,
        parent="R",
        chapter=2,
        scene=1,
        branch="A",
        step=1,
        attempt=1,
    )
    scope = dict(
        snapshot="s",
        materials=[],
        permission=1,
        prerequisites=[],
        budget=1,
        retry=0,
        purpose="核对",
        receiver="kimi",
        viewpoint="主角",
        template="pin",
        cutoff=0,
        moment=0,
        tools=[],
        contract=1,
    )
    with pytest.raises(ValueError, match="context"):
        wire.freeze(locator, {})
    packet = wire.freeze(locator, scope)
    assert packet.fingerprint == sha256(packet.data).hexdigest()
    raw = json.loads(packet.data)
    assert raw["context"] == scope and raw["locator"] == locator and raw["marks"] == []
    assert raw["body"].encode() == wire.body and raw["body_sha256"] == sha256(wire.body).hexdigest()
    assert b"permission" not in wire.body and "明天" not in repr(packet)
    assert wire.freeze(locator, scope | {"cutoff": 1}).fingerprint != packet.fingerprint
    for edit in (
        {"card": "P05"},
        {"revision": 2},
        {"mode": "alternate"},
        {"schema": True},
        {"step": 0},
        {"extra": 1},
    ):
        with pytest.raises(ValueError, match="locator"):
            wire.freeze(locator | edit, scope)
