"""Committed expectations are handwritten independently of the matcher and compiler."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.transport import transport_for
from novel.core.runtime import LogicalKey
from novel.gateway.schema import Reply, ReplyError, ReplySchema, StrictModel
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile.model import canonical
from tests.runtime.controls import Case, Controller

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]
ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/T09/two-questions.v1.json"
PIN = "4605adab1d8861874378976426d5928ebb0cd98e433a1864bdab3ec761a9dd32"
CONTROL = "e21df026f097a112ba47756608761cfc90d5bba2a2ebad6d3fc371aba968e998"
BASELINE = "1d41a06319c3c7b94d262f0b55dab57bb0c193112ac136a7b662dc19090cd0b3"
DEFAULT = ("题甲", "题乙", "证甲")
SHIFT = ("问120", "问4001", "证据09")
LINE = "册还在沈禾手里。"


class Cited(StrictModel):
    材料别号: str
    段号: int
    引句: str


class ReturnTask(StrictModel):
    决定: Literal["退回任务"]
    目标问题号: str
    退回原因: str
    依据: list[Cited]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def dependencies():
    protocol = ReplySchema(RoundKey("W03"), ReturnTask)
    return {
        "rules": "one-target-v1",
        "prompts": "two-lines-v1",
        "protocol": digest(protocol.output_format.encode()),
        "models": "kimi-k3.1-pro",
        "materials": "ledger-v1",
    }


@pytest.fixture
def api():
    import tests.transport as adapter

    return adapter


@pytest.fixture
def cfg(tmp_path):
    path = tmp_path / "replay.toml"
    path.write_text('space="replay"\nbudget_fen=100\n')
    return load_config(path, environ={})


def runtime(cfg, aliases=DEFAULT):
    data = {k: ("T09-v1/" + k).encode() for k in Case.REQUIRED}
    data["lock"] = (ROOT / "uv.lock").read_bytes()
    case = Case(
        "T09-two-questions",
        "7a" * 32,
        datetime(2026, 12, 14, 10, tzinfo=UTC),
        100,
        tuple((k, digest(v)) for k, v in data.items()),
        (),
    )
    service = Controller(cfg, case, CONTROL, data).runtime
    for i, alias in enumerate(aliases):
        key = LogicalKey(
            "证据" if i == 2 else "问题", "开书", "卷一/第一章", "编别号", "原案", i % 2 + 1
        )
        service.ids.bind(key, alias)
    return service


def freeze(aliases=DEFAULT, *, writing=False, attempt=1):
    first, second, evidence = aliases
    role = "W04" if writing else "W03"
    protocol = ReplySchema(RoundKey(role), None if writing else ReturnTask)
    ctx = {
        "snapshot": {"commission": 1, "plan": 1, "chapter": 0},
        "materials": [{"alias": evidence, "paragraph": 1, "text": LINE}],
        "permission": 3,
        "prerequisites": ["已获准"],
        "budget": 100,
        "retry": attempt - 1,
        "purpose": "试写" if writing else "取证",
        "receiver": "kimi-cn",
        "viewpoint": "沈禾",
        "template": "v1",
        "cutoff": 0,
        "moment": 2,
        "tools": [],
        "contract": 1,
    }
    user = f"{evidence} {LINE}"
    if not writing:
        ctx["questions"] = [{"alias": n, "subject": "沈禾"} for n in (first, second)]
        user = f"{first} 称谓\n{second} 交接\n{user}\n题乙是正文中的字样。"
    route = load_registry().rounds[protocol.key].route
    wire = {
        "model": route.model,
        "messages": [
            {"role": "system", "content": "按原话续写。" if writing else "只选一道题。"},
            {"role": "user", "content": user},
        ],
        "reasoning_effort": route.reasoning,
        "max_completion_tokens": route.max_output,
        "stream": writing,
    }
    if writing:
        wire["stream_options"] = {"include_usage": True}
    else:
        wire["response_format"] = {
            "type": "json_schema",
            "json_schema": json.loads(protocol.output_format),
        }
    body = json.dumps(wire, ensure_ascii=False, separators=(",", ":"))
    marks = [["evidence", body.index(evidence)]]
    if not writing:
        marks[:0] = [["first", body.index(first)], ["second", body.index(second)]]
    return {
        "locator": {
            "schema": 1,
            "card": role,
            "mode": "main",
            "revision": 1,
            "parent": "卷一/第一章",
            "chapter": 1,
            "scene": 1,
            "branch": "原案",
            "step": 1,
            "attempt": attempt,
        },
        "context": ctx,
        "marks": marks,
        "body": body,
        "body_sha256": digest(body.encode()),
    }


def replay(api, cfg, aliases=DEFAULT, receipts=()):
    raw = FIXTURE.read_bytes()
    fake = api.Replay(
        runtime(cfg, aliases), raw, PIN, dependencies=dependencies(), receipts=receipts
    )

    def forbidden(_):
        pytest.fail("回放不应创建真实客户端")

    return transport_for(cfg, replay=fake, live_factory=forbidden)


def send(adapter, packet):
    raw = canonical(packet).encode()
    return adapter(raw, fingerprint=digest(raw), verified=True)


def test_case_T09_known_vector_duplicate_and_new_attempt(api, cfg):
    base = freeze()
    assert digest(canonical(base).encode()) == BASELINE
    adapter = replay(api, cfg)
    with ThreadPoolExecutor(3) as pool:
        first, second, third = pool.map(lambda _: send(adapter, base), range(3))
    assert first is second is third and len(adapter.receipts()) == 1
    result = json.loads(first[0])
    assert (
        result["choices"][0]["finish_reason"] == "stop" and result["usage"]["total_tokens"] == 320
    )
    assert json.loads(result["choices"][0]["message"]["content"])["目标问题号"] == "题乙"
    changed = send(adapter, freeze(attempt=2))
    assert changed != first
    assert send(adapter, base) == first and len(adapter.receipts()) == 2
    frames = send(adapter, freeze(writing=True))
    assert frames[-1] == b"data: [DONE]\n\n"
    assert json.loads(frames[-2][6:])["usage"]["completion_tokens"] == 60
    adapter.finish()


def test_case_T09_alias_mapping_and_fault_enter_real_receiver(api, cfg):
    from novel.core.material import RecordRef, Request, Versions
    from novel.core.rights import Receiver
    from novel.prompts.compile import Block, compile_prompt

    adapter = replay(api, cfg, SHIFT)
    schema = ReplySchema(RoundKey("W03"), ReturnTask)
    req = Request("书", "run", 1, "首问", Versions("书", "s", 1, 0, 1, 1, 1, 3, 1), {})
    items = tuple(
        Block(s, "测试所需已验材料", RecordRef("书", "任务", i, 1))
        for i, s in enumerate(load_registry().rounds[schema.key].required, 1)
    )
    envelope = compile_prompt(
        req,
        schema.key,
        items,
        receiver=Receiver("W03", "kimi", "cn", 0, False, False),
        purpose="取证",
        cutoff=0,
        moment=2,
        output_format=schema.output_format,
    )

    def receive(events):
        choice = json.loads(events[0])["choices"][0]
        reply = Reply(choice["message"]["content"], choice["finish_reason"])
        return schema.receive(
            envelope,
            reply,
            check=lambda r: r.目标问题号 == SHIFT[1] and r.依据[0].材料别号 == SHIFT[2],
        )

    assert receive(send(adapter, freeze(SHIFT))).value.依据[0].引句 == LINE
    assert (
        adapter.receipts()[0].fingerprint == digest(canonical(freeze(SHIFT)).encode()) != BASELINE
    )
    with pytest.raises(ReplyError, match="semantic_rejection"):
        receive(send(adapter, freeze(SHIFT, attempt=2)))


def test_case_T09_dependencies_resume_and_reverse_order(api, cfg):
    adapter = replay(api, cfg)
    with pytest.raises(api.ReplayMismatch, match="dependency"):
        send(adapter, freeze(attempt=2))
    adapter = replay(api, cfg)
    first = send(adapter, freeze(writing=True))
    saved = adapter.receipts()
    reopened = replay(api, cfg, receipts=saved)
    assert send(reopened, freeze(writing=True)) == first and reopened.receipts() == saved
    send(reopened, freeze())
    send(reopened, freeze(attempt=2))
    reopened.finish()
    with pytest.raises(api.ReplayMismatch, match="unconsumed"):
        replay(api, cfg).finish()
    with pytest.raises(api.ReplayMismatch):
        replay(api, cfg, receipts=saved * 2)


def test_case_T09_envelope_and_approved_fixture_are_independent(api, cfg):
    fixed = FIXTURE.read_bytes()
    with pytest.raises(api.ReplayMismatch):
        api.Replay(runtime(cfg), fixed + b" ", PIN, dependencies=dependencies())
    with pytest.raises(api.ReplayMismatch):
        api.Replay(runtime(cfg), fixed, PIN, dependencies=dependencies() | {"rules": "changed"})
    actual = canonical(freeze(SHIFT)).encode()
    for verified, fp in [(False, digest(actual)), (True, BASELINE), (1, digest(actual))]:
        with pytest.raises(api.ReplayMismatch):
            replay(api, cfg, SHIFT)(actual, fingerprint=fp, verified=verified)


def test_case_T09_first_mismatch_and_no_new_expected(api, cfg):
    for key, value in (
        ("permission", 4),
        ("template", "v2"),
        ("prerequisites", ["未证"]),
        ("budget", True),
        ("retry", 1),
        ("private", "不得显示正文"),
    ):
        adapter = replay(api, cfg)
        wrong = freeze()
        wrong["context"][key] = value
        with pytest.raises(api.ReplayMismatch) as failure:
            send(adapter, wrong)
        assert "context" in str(failure.value) and str(value) not in str(failure.value)
        assert not adapter.receipts()
        with pytest.raises(api.ReplayMismatch):
            send(adapter, freeze())
    for changed in ("branch", "target", "literal", "field_order", "alias_position", "derived"):
        wrong = freeze()
        if changed == "branch":
            wrong["locator"]["branch"] = "旁案"
        elif changed == "target":
            wrong["context"]["questions"].reverse()
        elif changed == "literal":
            wrong["body"] = wrong["body"].replace("题乙是正文", "题甲是正文")
        elif changed == "field_order":
            wrong["body"] = canonical(json.loads(wrong["body"]))
        elif changed == "alias_position":
            wrong["marks"][1][1] = wrong["body"].rindex("题乙")
        else:
            wrong["body_sha256"] = "0" * 64
        if changed != "derived":
            wrong["body_sha256"] = digest(wrong["body"].encode())
        with pytest.raises(api.ReplayMismatch):
            send(replay(api, cfg), wrong)
    assert digest(FIXTURE.read_bytes()) == PIN


def test_case_T09_reject_bad_registrations_and_false_citation(api, cfg):
    # Give deliberately damaged synthetic inputs their own test-only digest so
    # these checks reach the inner validation beyond the pinned-file gate.
    def damaged(data):
        raw = canonical(data).encode()
        return api.Replay(runtime(cfg), raw, digest(raw), dependencies=dependencies())

    data = json.loads(FIXTURE.read_bytes())
    data["reviewed"] = False
    with pytest.raises(api.ReplayMismatch, match="fixture_version"):
        damaged(data)
    data["reviewed"] = True
    event = data["events"][0]
    data["events"].append(event)
    with pytest.raises(api.ReplayMismatch, match="duplicate_event"):
        damaged(data)
    data["events"].pop()
    event["frames"][0] = event["frames"][0].replace(LINE, "并非获准段落")
    wrong = damaged(data)
    with pytest.raises(api.ReplayMismatch, match="wrong_evidence"):
        send(wrong, freeze())
    assert not wrong.receipts()

    prior = replay(api, cfg)
    send(prior, freeze())
    with pytest.raises(api.ReplayMismatch, match="stale_receipt"):
        replay(api, cfg, SHIFT, receipts=prior.receipts())


def test_case_T09_unknown_locator_or_unbound_number_fails_closed(api, cfg):
    packet = freeze()
    packet["locator"]["attempt"] = 3
    with pytest.raises(api.ReplayMismatch, match="locator.attempt"):
        send(replay(api, cfg), packet)
    with pytest.raises(api.ReplayMismatch, match="unbound_identifier"):
        send(replay(api, cfg, DEFAULT[:2]), freeze())
