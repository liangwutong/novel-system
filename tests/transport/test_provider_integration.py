"""T04. Pin the independent §2.2–2.3 wire examples before running any adapter."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.transport import transport_for
from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, compile_prompt
from tests.runtime.controls import Case, Controller
from tests.transport import Replay

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]
ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/T04/routes.v1.json"
CONTROL = "e77eec000a736c4ee7b9a94022c83abc8bdbda803d7b3672d78e4620aee51048"
PIN = "70e66595a3b95e77fd373631dbb39a32dd10d681036840fb00e0c2c901aff626"
URLS = {
    "kimi": "https://api.moonshot.cn/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "deepseek": "https://api.deepseek.com",
}


class Extract(StrictModel):
    段号: int
    引句: str


class Review(StrictModel):
    结论: Literal["通过"]
    依据: str


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj, *, sort=True):
    return json.dumps(obj, sort_keys=sort, ensure_ascii=False, separators=(",", ":")).encode()


def reference(card, example):
    key = RoundKey(card)
    schema = ReplySchema(key, {"I01": Extract, "V02": Review}.get(card))
    slots = load_registry().rounds[key].required
    items = tuple(
        Block(slot, text, RecordRef("甲", "材料", i, 1))
        for i, (slot, text) in enumerate(zip(slots, example["materials"], strict=True), 1)
    )
    provider = example["provider"]
    prompt = compile_prompt(
        Request("甲", "离线", 1, card, Versions("甲", "s1", 1, 0, 1, 1, 1, 1, 1), {}),
        key,
        items,
        receiver=Receiver(card, provider, "cn", 0, False, False),
        purpose="联调",
        cutoff=0,
        moment=2,
        output_format=schema.output_format,
    )
    # Only the two approved messages and the ordered T03 field definition are shared.
    body = {
        "model": example["model"],
        "messages": [
            {"role": "system", "content": prompt.system},
            {"role": "user", "content": prompt.user},
        ],
        **example["params"],
    }
    if card == "I01":
        body["response_format"]["json_schema"] = json.loads(schema.output_format)
    wire = encode(body, sort=False)
    request = {
        "locator": {
            "schema": 1,
            "card": card,
            "mode": "main",
            "revision": 1,
            "parent": "甲",
            "chapter": 1,
            "scene": 1,
            "branch": "原案",
            "step": 1,
            "attempt": 1,
        },
        "context": {
            "snapshot": "s1",
            "materials": example["materials"],
            "permission": 1,
            "prerequisites": [],
            "budget": 100,
            "retry": 0,
            "purpose": "联调",
            "receiver": provider,
            "viewpoint": "沈禾",
            "template": prompt.template.digest,
            "cutoff": 0,
            "moment": 2,
            "tools": [],
            "contract": 1,
        },
        "body": wire.decode(),
        "body_sha256": digest(wire),
        "marks": [],
    }
    event = {
        "name": card,
        "request": request,
        "sha256": digest(encode(request)),
        "after": [],
        "bindings": {},
        "frames": example["frames"],
        "output_marks": [],
        "fault": None,
        "evidence": False,
    }
    return prompt, schema, event


def samples():
    raw = FIXTURE.read_bytes()
    routes = json.loads(raw)
    rows = [reference(card, example) for card, example in routes.items()]
    deps = {
        "rules": "T04-v1",
        "prompts": [p.template.digest for p, _, _ in rows],
        "protocol": [digest(s.output_format.encode()) for _, s, _ in rows],
        "models": [row["model"] for row in routes.values()],
        "materials": digest(raw),
    }
    bundle = encode(
        {
            "schema": 1,
            "reviewed": True,
            "case": "T04-routes",
            "dependencies": deps,
            "initial": "s1",
            "assertions": ["wire", "usage", "accepted"],
            "events": [event for _, _, event in rows],
        }
    )
    data = {k: encode(deps.get(k, "T04/" + k)) for k in Case.REQUIRED}
    data.update(lock=(ROOT / "uv.lock").read_bytes(), objects=raw)
    case = Case(
        "T04-routes",
        "84" * 32,
        datetime(2026, 12, 14, tzinfo=UTC),
        100,
        tuple((k, digest(value)) for k, value in data.items()),
        (),
    )
    return case, data, bundle, deps, rows


def test_case_T04_three_wire_examples_to_replay_and_schema(tmp_path):
    base, profile = tmp_path / "base.toml", tmp_path / "profile.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{name}="{url}"\n' for name, url in URLS.items())
    )
    profile.write_text('space="replay"\nbudget_fen=100\n')
    cfg = load_config(profile, base=base, environ={})
    case, data, bundle, deps, rows = samples()
    runtime = Controller(cfg, case, CONTROL, data).runtime
    replay = transport_for(cfg, replay=Replay(runtime, bundle, PIN, dependencies=deps))

    from novel.gateway.providers import compile_request
    from novel.gateway.providers.response import parse_response

    expected = {
        "W04": "沈禾把账册递了过去。",
        "I01": Extract(段号=1, 引句="沈禾须亲手将原账册交给许川。"),
        "V02": Review(结论="通过", 依据="沈禾把账册递了过去。"),
    }
    for i, (compiled, schema, event) in enumerate(rows):
        card, req = event["name"], event["request"]
        stream = card == "W04"
        wire = compile_request(cfg.gateway, compiled, stream=stream)
        assert wire.url == URLS[req["context"]["receiver"]] + "/chat/completions"
        assert digest(wire.body) == req["body_sha256"]
        assert wire.input_bound == len(wire.body)  # Default UTF-8 bound, including route fields.
        frozen = wire.freeze(req["locator"], req["context"])
        assert frozen.fingerprint == event["sha256"]
        frames = replay(frozen.data, fingerprint=frozen.fingerprint, verified=True)
        result = parse_response(wire.route, frames, stream=stream, elapsed_ns=10)
        assert result.status == "ok"
        usage = result.usage
        assert (usage.prompt_tokens, usage.completion_tokens) == (300 + i, 60 + i)
        assert usage.reasoning_tokens == (45, None, 40)[i]
        if card == "V02":
            assert (usage.cached_tokens, usage.uncached_tokens) == (42, 260)
        assert "只供推理" not in repr(result)
        accepted = schema.receive(
            compiled, result.reply, check=lambda value, want=expected[card]: value == want
        )
        assert accepted.value == expected[card]
    replay.finish()
