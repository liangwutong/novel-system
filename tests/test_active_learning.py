"""G09–G13. Exercise the selected source, not just the prompt templates."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.core.rights import RightsError
from novel.gateway.dispatch import Gateway
from novel.gateway.providers import compile_request
from novel.prompts.routes import FLASH, PRO
from tests import test_learning_compose as compose
from tests import test_learning_receipts as trace
from tests import test_library_prefix as prefix
from tests import test_library_reading as reading
from tests import test_library_selection as choose
from tests.test_active_approval_receive import prose
from tests.test_commission_extract import meter
from tests.test_learning_receipts import case as ledger_case  # noqa: F401
from tests.test_library_processes import Tape
from tests.test_provider_response import event
from tests.transport.test_provider_integration import encode

pytestmark = pytest.mark.offline


@pytest.fixture(autouse=True)
def native(monkeypatch, active_evidence):
    prepare = Gateway.prepare
    seen = set()

    def observe(self, job):
        packet = prepare(self, job)
        key = packet.frozen.fingerprint
        if key not in seen:
            active_evidence(packet.compiled, packet.wire)
            seen.add(key)
        return packet

    def reply(self, raw, *, fingerprint, verified):
        assert verified and fingerprint in seen and sha256(raw).hexdigest() == fingerprint
        packet = json.loads(raw)
        card, mode = (packet["locator"][name] for name in ("card", "mode"))
        body = json.loads(packet["body"])
        if isinstance(self, trace.Tape):
            self.calls.append(packet)
        else:
            self.calls.append(((card, mode), body["messages"][-1]["content"]))
        assert "tools" not in body
        if card == "W04":
            assert body["model"] == PRO and body["stream"]
            assert body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in body
            return prose(trace.r.TEXT)
        key, answer = self.frames.pop(0)
        assert key == (card if isinstance(self, trace.Tape) else (card, mode))
        gather = (card, mode) == choose.GATHER
        model = FLASH if gather or card == "W01" else PRO
        assert body["model"] == model and body["thinking"] == {"type": "enabled"}
        assert body["reasoning_effort"] == ("low" if gather else "high")
        assert body["max_tokens"] == (4096 if gather else 24576 if card == "L06" else 12288)
        assert not body["stream"] and body["response_format"] == {"type": "json_object"}
        frame = event(model, encode(answer).decode(), "stop", stream=False, usage=meter(900, 90))
        return (encode(frame | {"id": "synthetic-" + fingerprint[:16]}),)

    monkeypatch.setattr(Gateway, "prepare", observe)
    monkeypatch.setattr(Tape, "__call__", reply)
    monkeypatch.setattr(trace.Tape, "__call__", reply)


def test_case_G09_active_expand_before_selection_and_withdraw(tmp_path):
    with choose.session(tmp_path) as d:
        expanded = dict(决定="扩读原作", 候选号=1, 范围=[choose.span(2)], 所缺="核对归还后果")
        choice = choose.used()
        choice["原段依据"].append(choose.mark(1, 2, choose.TEXT[1]))
        choice["选段"][0]["连读范围"] = [choose.span(1, 2)]
        d.tape.frames = [
            (choose.GATHER, expanded),
            (choose.GATHER, choose.STOP),
            (choose.SELECT, choice),
        ]
        result = d.selector.run()
        assert not d.tape.frames and d.selector.run() == result and len(d.tape.calls) == 3
        before, after, final = [s for _, s in d.tape.calls]
        assert "原段中哪一步可转用" not in before and "原段中哪一步可转用" not in after
        assert "跨题材" in final and "可转用" in final and "避用处" in final
        assert "无合适材料" in final
        assert choose.TEXT[1] not in before and choose.TEXT[1] in after and choose.TEXT[1] in final
        assert all(choose.TEXT[2] not in s and choose.BOOK not in s for _, s in d.tape.calls)
        assert d.reads.current().expansions == 1 and not result.parts[0].long
        assert result.parts[0].reading.citations[0].quote.splitlines() == list(choose.TEXT[:2])
        d.ledger.revoke(next(iter(d.display.values())))
        with pytest.raises(RightsError):
            d.selector.run()
        assert len(d.tape.calls) == 3


def test_case_G10_active_batch_merge_cannot_reuse_revoked_read(tmp_path):
    with reading.session(tmp_path, lines=choose.TEXT, limit=max(map(len, choose.TEXT))) as d:
        d.tape.frames = [
            *reading.select(3),
            *((reading.BATCH, reading.batch(n, 3)) for n in range(1, 4)),
            (reading.MERGE, reading.merged(1, 3)),
        ]
        (result,) = d.reading.run()
        assert result.complete and not d.tape.frames
        assert [key for key, _ in d.tape.calls][2:] == [reading.BATCH] * 3 + [reading.MERGE]
        assert all(text in d.tape.calls[-1][1] for text in choose.TEXT)
        assert d.reading.run() == (result,) and len(d.tape.calls) == 6
        d.ledger.revoke(d.grant)
        with pytest.raises(RightsError):
            d.reading.run()
        assert len(d.tape.calls) == 6


def test_case_G11_active_blind_stop_has_no_later_choice(tmp_path):
    requests = []
    for suffix in (prefix.LEFT, prefix.RIGHT):
        folder = tmp_path / str(len(requests))
        folder.mkdir()
        with reading.session(folder, lines=(prefix.EARLY + prefix.AFTER, suffix)) as d:
            d.tape.frames = [
                *prefix.approval(),
                (prefix.STOP, prefix.first()),
                (prefix.CONTRAST, prefix.later(suffix)),
                *prefix.ordinary(),
            ]
            (result,) = d.reading.run(focus="秘密与重释")
            assert result.comparison.follow.新增依据[0].原句 == suffix
            before, after = [msg for _, msg in d.tape.calls[2:4]]
            assert result.comparison.visible_digest == sha256(before.encode()).hexdigest()
            assert result.comparison.visible_digest != sha256(after.encode()).hexdigest()
            assert prefix.EARLY in before and suffix not in before and suffix in after
            assert prefix.AFTER not in before and "隐名" not in before
            requests.append(before)
    assert requests[0] == requests[1]


@pytest.mark.parametrize("key", compose.KEYS)
def test_case_G12_active_original_passage_inside_host_wire(tmp_path, key, active_evidence):
    cfg = load_config(
        Path(__file__).resolve().parents[1] / "config/deepseek.example.toml", environ={}
    )
    writer = key.card == "W04"
    with compose.scene(tmp_path, key, two=not writer) as d:
        package = d.prepare()
        wire = compile_request(cfg.gateway, package.compiled, stream=package.job.stream)
        active_evidence(package.compiled, wire)
        body = json.loads(wire.body)
        assert body["model"] == PRO and body["stream"] is writer
        assert package.compiled.template.parts[-1] == "L08" and "tools" not in body
        text = body["messages"][-1]["content"]
        assert choose.TEXT[0] in text and (choose.OTHER in text) is not writer
        assert all(s not in text for s in ("结尾还是", "动作先于请求", "不得借用物件", choose.BOOK))
        if writer:
            assert (
                text.index(choose.TEXT[0])
                < text.index("本书材料本书原段")
                < text.index("本书材料接缝")
            )
        assert d.composer.recheck(package).fingerprint == package.fingerprint
        d.ledger.revoke(d.target.offers[0].grant)
        with pytest.raises((RightsError, PermissionError)):
            d.composer.recheck(package)


@pytest.mark.parametrize("withdraw", [True, False])
def test_case_G13_active_writer_after_review_or_revoke(ledger_case, withdraw):  # noqa: F811
    d = ledger_case
    if withdraw:
        trace.stage(d)
        d.ledger.stop(d.grant.catalog, d.source.search, "display")
        with pytest.raises(PermissionError, match="missing_approval"):
            d.draft.submit(d.gateway, trace.w.claim(d.gateway, 2))
        assert d.restart().trace(d.packet).state == "拟发" and len(d.tape.calls) == 3
        return
    trace.submit(d)
    assert d.restart().trace(d.packet).state == "已发送" and not d.ledger.find(chapter=1)
    trace.choose(d)
    assert d.restart().trace(d.packet).state == "已选" and not d.ledger.find(chapter=1)
    trace.lock(d)
    assert d.restart().trace(d.packet).state == "已写"
    d.ledger.stop(d.grant.catalog, d.grant.fingerprint, "display")
    assert d.ledger.lines(d.packet, 1)[0].quote == trace.FINAL and len(d.tape.calls) == 4
