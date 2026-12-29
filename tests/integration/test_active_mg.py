"""Reopen the anonymous workspace and compare the received reading windows to the sent packets."""

import json

import pytest

from novel.gateway.dispatch import Gateway
from novel.library.reading import events
from novel.prompts.routes import FLASH, PRO
from novel.storage.sqlite import Database
from tests.integration.learning.collection import collection
from tests.integration.learning.delivery import approve
from tests.integration.learning.reading import study
from tests.integration.learning.replay import Script, config, script
from tests.integration.learning.test_chain import inquiry
from tests.integration.test_stage_learning import check_batches

pytestmark = pytest.mark.offline


def test_case_MG_active_reopen_anonymous_reading_after_approval(
    tmp_path, monkeypatch, active_evidence
):
    submit = Gateway._send
    replay = Script.__call__
    calls = {}

    def track(self, job, lease, packet, prior):
        active_evidence(packet.compiled, packet.wire)
        key = packet.wire.key
        if key.card == "L06":
            assert packet.compiled.reading.use.receiver == packet.compiled.receiver
            assert packet.compiled.reading.use.project == job.request.book_id
            assert packet.frozen.fingerprint not in calls
            quotes = packet.compiled.reading.citations
            assert quotes and all(q.quote in packet.compiled.user for q in quotes)
            calls[packet.frozen.fingerprint] = (
                job.request.task_id,
                key.mode,
                tuple(s.bounds for s in packet.compiled.reading.selections),
            )
        return submit(self, job, lease, packet, prior)

    def answer(self, raw, *, fingerprint, verified):
        key = self.queue[0][0]
        model = FLASH if key[0] == "W01" or key == ("L05", "gather") else PRO
        body = json.loads(json.loads(raw)["body"])
        assert body["model"] == model and not body["stream"]
        if key[0] == "L06":
            assert calls[fingerprint][1] == key[1] and body["reasoning_effort"] == "high"
        self.archived_models[key] = model
        return replay(self, raw, fingerprint=fingerprint, verified=verified)

    monkeypatch.setattr(Gateway, "_send", track)
    monkeypatch.setattr(Script, "__call__", answer)
    cfg = config(tmp_path)
    with Database(tmp_path / "book.db", subject=cfg.subject, book_id="甲") as db:
        main = script(db, cfg, book=True)
        topic, permit, raw = inquiry(main, 0)
        alias = "learning_" + json.loads(raw)["匿名请求号"]
        with collection(tmp_path, main.gateway()) as books:
            with study(tmp_path, main, books, raw, 0) as samples:
                check_batches(books, samples)
                approve(main, books, samples, 0, topic, permit)
                before = events(samples.driver.service.db)
                assert not main.queue and not samples.driver.queue
                assert {mode for _, mode, _ in calls.values()} == {
                    "stop",
                    "contrast",
                    "batch",
                    "merge",
                }
            with Database(
                tmp_path / (alias + ".db"), subject=cfg.subject, book_id=alias
            ) as reopened:
                assert events(reopened) == before
                recorded = reopened.read(
                    lambda c: {
                        (r[0], r[1]): r[2]
                        for r in c.execute(
                            """SELECT t.task_id,t.attempt,t.input_sha256 FROM task_calls t JOIN dispatch_replies r
                        USING(book_id,task_id,attempt) WHERE r.status='accepted'"""
                        )
                    }
                )
                receipts = {
                    recorded[e.task, e.attempt]: (e.task, e.mode, e.sent)
                    for e in before
                    if e.role == "L06"
                }
                assert receipts == calls
        assert not events(db)
