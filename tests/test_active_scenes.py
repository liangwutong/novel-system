"""G01. Actual L01 dispatch on licensed synthetic chapters, with no answer in the request."""

import json

import pytest

from novel.core.rights import RightsError, Window
from novel.core.runtime import Phase
from novel.gateway.dispatch import DispatchError, journal
from novel.library.evidence import Event, Name
from novel.library.scenes import Scenes
from novel.prompts.routes import FLASH
from tests import test_library_scenes as sample
from tests.test_commission_extract import meter
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("case", ["complete", "missing", "bad_expansion", "broken_voice"])
def test_case_G01_active_native_seam(tmp_path, monkeypatch, active_evidence, case):
    chapters = (sample.A,) if case == "missing" else (sample.A, sample.B)
    with sample.workspace(tmp_path, chapters=chapters) as (args, tape, rights):
        gateway, _, grant, _ = args
        compiled = {}
        prepare = gateway.prepare

        def capture(job):
            packet = prepare(job)
            compiled[packet.frozen.fingerprint] = packet
            return packet

        def respond(self, raw, *, fingerprint, verified):
            packet = compiled.pop(fingerprint)
            assert self is tape and verified and packet.frozen.data == raw
            active_evidence(packet.compiled, packet.wire)
            body = json.loads(packet.wire.body)
            assert body["model"] == FLASH and body["reasoning_effort"] == "low"
            assert body["thinking"] == {"type": "enabled"} and body["max_tokens"] == 8192
            assert not body["stream"] and body["response_format"] == {"type": "json_object"}
            loc = json.loads(raw)["locator"]
            assert loc["card"] == "L01" and loc["mode"] == "main"
            msg = body["messages"][-1]["content"]
            assert all(
                word not in msg
                for word in ("标题藏有后卷秘密", "书名须隔离", "来源须隔离", "小禾递出账本")
            )
            self.calls.append((loc["scene"], loc["step"], msg))
            answer = sample.reply(loc["scene"])
            if case == "bad_expansion" and loc["scene"] == 3 and loc["step"] == 1:
                answer["场景"][0]["声音"][0]["原句"][0]["扩引"] = "小禾递账。不存在的后句。"
            if case == "broken_voice" and loc["scene"] == 3 and loc["step"] == 1:
                answer["场景"][0]["声音"][0]["原句"] = [
                    sample.mark(sample.GIVE[:-1]),
                    sample.mark(sample.OTHER, 2),
                ]
            frame = event(
                FLASH, encode(answer).decode(), "stop", stream=False, usage=meter(400, 160)
            )
            return (encode(frame | {"id": f"synthetic{len(self.calls)}"}),)

        monkeypatch.setattr(gateway, "prepare", capture)
        monkeypatch.setattr(sample.Answers, "__call__", respond)

        def run():
            return Scenes(*args, limit=13).run()

        report = run()
        expected = [(1, 1), (2, 1)]
        if case != "missing":
            expected.append((3, 1))
        if case in ("bad_expansion", "broken_voice"):
            assert not report.groups and not report.chapters
            reason = "missing_quote" if case == "bad_expansion" else "broken_voice"
            assert [(g.batch, g.reason) for g in report.gaps] == [(3, reason)]
            report = run()
            expected.append((3, 2))
            assert sample.REACH not in tape.calls[-1][2]
            if case == "broken_voice":
                assert "单独引用一段" in tape.calls[-1][2]
        assert not report.gaps and report.chapters == tuple(
            (n, digest(ch.encode())) for n, ch in enumerate(chapters, 1)
        )
        (group,) = report.groups
        (action,) = (r for r in group.records if isinstance(r.data, Event))
        second = tape.calls[1][2]
        assert all(piece in second for piece in (sample.ASK, sample.REACH, "上批接缝", "账本去向"))
        if case == "missing":
            assert len(report.open) == 1 and action.data.result is None
            assert [q.text for q in action.quotes] == [sample.ASK, sample.REACH]
        else:
            assert sample.GIVE in second and sample.GIVE in tape.calls[2][2]
            assert [b.responsibility for b, _ in report.annotations] == [
                Window(1, 0, 1, len(sample.ASK)),
                Window(2, 0, 2, len(sample.REACH)),
                Window(3, 0, 4, len(sample.OTHER)),
            ]
            assert not report.open and action.data.result == "小禾递出账本"
            assert [q.text for q in action.quotes] == [sample.ASK, sample.REACH, sample.GIVE]
            assert len({r.data.person for r in group.records if isinstance(r.data, Name)}) == 2

        assert run() == report
        rights.revoke(grant)
        with pytest.raises(RightsError):
            run()
        assert [(batch, step) for batch, step, _ in tape.calls] == expected


@pytest.mark.parametrize("case", ["resume", "twice", "revoked"])
def test_case_G01_active_reopen_rejected_scene(tmp_path, monkeypatch, active_evidence, case):
    with sample.workspace(tmp_path, chapters=(sample.ASK,)) as (args, tape, rights):
        gateway, _, grant, _ = args
        service = gateway.service
        seal = gateway._seal
        packets = {}

        def capture(*args, **kwargs):
            packet = seal(*args, **kwargs)
            packets[packet.frozen.fingerprint] = packet
            return packet

        def respond(self, raw, *, fingerprint, verified):
            packet = packets.pop(fingerprint)
            assert verified and packet.frozen.data == raw and self is tape
            active_evidence(packet.compiled, packet.wire)
            self.calls.append(packet)
            answer = sample.reply(1)
            if len(self.calls) == 1 or case == "twice":
                answer["场景"][0]["关系"] = [{"错误字段": "不应带入复读"}]
            frame = event(
                FLASH, encode(answer).decode(), "stop", stream=False, usage=meter(400, 160)
            )
            return (encode(frame | {"id": f"synthetic{len(self.calls)}"}),)

        def interrupt(event):
            if event.phase == Phase.AFTER_RECEIVE:
                raise InterruptedError("after_rejection")

        monkeypatch.setattr(gateway, "_seal", capture)
        monkeypatch.setattr(sample.Answers, "__call__", respond)
        with monkeypatch.context() as paused:
            paused.setattr(tape.runtime.clock, "pause", interrupt)
            with pytest.raises(InterruptedError, match="after_rejection"):
                Scenes(*args).run()
        first = service.latest(2)
        rejected = journal.load(service.db, first)
        assert first.attempt == 1 and rejected.status == "schema_error"
        assert rejected.result.reply is None and rejected.result.usage
        if case == "revoked":
            rights.revoke(grant)
            with pytest.raises(RightsError):
                Scenes(*args).run()
            assert len(tape.calls) == 1
            return
        if case == "twice":
            with pytest.raises(DispatchError, match="schema_error"):
                Scenes(*args).run()
            with pytest.raises(DispatchError, match="extraction_rejected"):
                Scenes(*args).run()
        else:
            report = Scenes(*args).run()
            assert report.chapters == ((1, digest(sample.ASK.encode())),)
            assert Scenes(*args).run() == report
        original, follow = tape.calls
        assert service.latest(2).attempt == 2 and service.latest(3) is None
        assert follow.reread_of == first.input_sha256 == original.frozen.fingerprint
        assert follow.compiled.reading.fingerprint == original.compiled.reading.fingerprint
        message = json.loads(follow.wire.body)["messages"][-1]["content"]
        assert sample.ASK in message and "不应带入复读" not in message
        assert "原状" in message and "字段" in message
