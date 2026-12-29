"""G15. Current-plan dispatch from anonymization through five reviewed learning packets."""

import json

import pytest

from novel.gateway.dispatch import Gateway
from novel.prompts.routes import FLASH, PRO
from novel.storage.sqlite import Database
from tests.test_learning_compose import KEYS

from .collection import collection
from .delivery import approve, compare
from .reading import study
from .replay import Script, config, script
from .test_chain import inquiry

pytestmark = pytest.mark.offline


def test_case_G15_active_five_hosts_and_authorized_readback(tmp_path, monkeypatch, active_evidence):
    seen = set()
    sent = set()
    hosts = set()
    prepare = Gateway.prepare

    def inspect(self, job):
        packet = prepare(self, job)
        if packet.frozen.fingerprint in seen:
            return packet
        seen.add(packet.frozen.fingerprint)
        key = packet.wire.key
        body = json.loads(packet.wire.body)
        active_evidence(packet.compiled, packet.wire)
        if "L08" in packet.compiled.template.parts:
            hosts.add(key)
            assert key in KEYS and body["model"] == PRO and "tools" not in body
            assert body["stream"] == (key.card == "W04")
            if key.card == "W04":
                assert body["thinking"] == {"type": "disabled"}
                assert body["messages"][-1]["content"].endswith("“我爹呢？”")
            else:
                assert body["reasoning_effort"] == "high"
        return packet

    replay = Script.__call__

    def answer(self, raw, *, fingerprint, verified):
        key = self.queue[0][0]
        assert fingerprint in seen and key[0] in ("L04", "L05", "L06", "L07", "W01")
        model = FLASH if key[0] in ("L07", "W01") or key == ("L05", "gather") else PRO
        body = json.loads(json.loads(raw)["body"])
        assert body["model"] == model and not body["stream"]
        assert body["reasoning_effort"] == ("low" if key == ("L05", "gather") else "high")
        sent.add(key)
        self.archived_models[key] = model
        return replay(self, raw, fingerprint=fingerprint, verified=verified)

    monkeypatch.setattr(Gateway, "prepare", inspect)
    monkeypatch.setattr(Script, "__call__", answer)
    cfg = config(tmp_path)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        main = script(db, cfg, book=True)
        inquiry(main, 5)
        assert sent == {("L04", "main")}
        with collection(tmp_path, main.gateway()) as books:
            for i, _ in enumerate(KEYS):
                topic, permit, raw = inquiry(main, i)
                with study(tmp_path, main, books, raw, i) as samples:
                    evidence = approve(main, books, samples, i, topic, permit)
                    if i == 0:
                        held = evidence
            compare(main, books, held)
    assert hosts == set(KEYS)
    assert sent == {
        ("L04", "main"),
        ("W01", "main"),
        ("L05", "gather"),
        ("L05", "select"),
        ("L06", "batch"),
        ("L06", "merge"),
        ("L06", "stop"),
        ("L06", "contrast"),
        ("L07", "plan"),
    }
