"""D02. A compact reanalysis needs two settled length stops on the same frozen batch."""

import json
from dataclasses import replace

import pytest

from novel.book import extract
from novel.bootstrap.database import book_database, catalog_database
from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import DispatchError, Gateway
from novel.prompts.routes import FLASH, PRO
from ops import story_serial
from tests.test_active_intake import OPENING
from tests.test_active_intake import commission as commission
from tests.test_commission_extract import SECOND, THIRD, answer, meter
from tests.test_provider_response import event
from tests.transport.test_provider_integration import digest, encode

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "outcome", ["ok", "crash", "truncated", "unbilled", "wrong_quote", "repair"]
)
def test_case_D02_compact_reanalysis_of_exhausted_batch(
    commission, monkeypatch, active_evidence, outcome
):
    cfg, rt, submit = commission
    book = submit(target_chars=1_500_000)["book_id"]
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    seen = []
    original = Gateway._send

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
            req = job.request
            if req.parent != 1:
                assert req.parent == 3 and req.payload["batch"] == 2
                assert req.payload["original"] == seen[1]
                for wrong in (
                    replace(req, parent=1),
                    replace(req, task_id=999),
                    replace(req, payload=dict(req.payload, batch=1)),
                ):
                    assert not self.authority.lookup(wrong, job.blocks[0], job.receiver, "summary")
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            body = json.loads(envelope["body"])
            assert body["model"] == FLASH and body["reasoning_effort"] == "low"
            usage, finish = meter(350, 80), "stop"
            if envelope["context"]["purpose"] == "probe":
                value = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                assert envelope["locator"]["card"] == "I01"
                seen.append(fingerprint)
                msg = body["messages"][1]["content"]
                assert all(s in msg for s in (OPENING, SECOND, THIRD))
                assert ("独立精简提取" in msg) == (len(seen) == 4)
                value = answer(1 if len(seen) == 1 else 2)
                if len(seen) in (2, 3) or outcome == "truncated" and len(seen) == 4:
                    finish, usage = "length", meter(350, body["max_tokens"])
                    if len(seen) == 3 and outcome == "unbilled":
                        del usage["prompt_cache_miss_tokens"]
                if len(seen) == 4 and outcome == "wrong_quote":
                    value["条目"][0]["段号与原句"][0]["原句"] = "取回签条。"
            text = "" if finish == "length" else encode(value).decode()
            if outcome == "repair" and len(seen) == 4:
                text = "```json\n" + text + "\n```"
            frame = event(FLASH, text, finish, stream=False, usage=usage)
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    def read(fn):
        with book_database(cfg, book) as db:
            return db.read(fn)

    with catalog_database(cfg) as cat:
        account = Accounting(Ledger(cat, rt), policies)

        def run(**kw):
            return story_serial.run(cfg, account, replay=Tape(), book_id=book, through="I01", **kw)

        assert run()["remaining"] == (1, 2)

        def packets(c):
            return [
                tuple(r)
                for r in c.execute(
                    "SELECT task_id,manifest,packet FROM extract_batches ORDER BY batch"
                )
            ]

        initial = read(packets)
        with pytest.raises(PermissionError):
            run(send=True, compact_extract=2)
        with pytest.raises(DispatchError, match="truncated"):
            run(send=True)
        rt.clock.seconds += 100
        with pytest.raises((DispatchError, PermissionError), match="reread_source|wrong_recovery"):
            run(compact_extract=2)
        with pytest.raises(DispatchError, match="truncated"):
            run(send=True, reread_length=2)
        rt.clock.seconds += 100
        assert len(seen) == 3 and read(packets) == initial
        assert seen[:2] == [r[2] for r in initial]
        previous = account.ledger.balance(book)
        if outcome == "unbilled":
            with pytest.raises((PermissionError, DispatchError), match="unreconciled"):
                run(compact_extract=2)
            assert account.ledger.balance(book) == previous and previous.held
            assert len(seen) == 3 and read(packets) == initial
            return
        assert run(compact_extract=2)["remaining"] == (2,)
        active = read(packets)
        assert active[0] == initial[0] and active[1][1] == initial[1][1]
        assert active[1][0] != initial[1][0] and active[1][2] not in seen
        assert run(compact_extract=2)["remaining"] == (2,) and read(packets) == active
        assert len(seen) == 3 and previous == account.ledger.balance(book)
        if outcome in ("ok", "crash"):
            if outcome == "crash":

                def stop_after_child(worker):
                    if not worker.pending():
                        raise RuntimeError("restart")

                with monkeypatch.context() as interrupted:
                    interrupted.setattr(extract.compact, "collect", stop_after_child)
                    with pytest.raises(RuntimeError, match="restart"):
                        run(send=True)
                with pytest.raises(ValueError, match="incomplete_extraction"):
                    read(lambda c: extract.results(c, book))
            else:
                assert run(send=True)["stage"] == "D02"
            assert run()["stage"] == "D02"
            assert len(read(lambda c: extract.results(c, book))) == 2
            assert (
                read(
                    lambda c: [
                        r[0]
                        for r in c.execute(
                            "SELECT state FROM tasks WHERE kind='extract' ORDER BY task_id"
                        )
                    ]
                )
                == ["done"] * 3
            )
            with pytest.raises(PermissionError):
                run(compact_extract=2)
        else:
            reason = "truncated" if outcome == "truncated" else "schema_error"
            with pytest.raises(DispatchError, match=reason):
                run(send=True)
            rt.clock.seconds += 100
            with pytest.raises((DispatchError, PermissionError, ValueError)):
                run(compact_extract=2)
            with pytest.raises((DispatchError, PermissionError, ValueError)):
                run(send=True, reread_length=2)
            with pytest.raises(ValueError, match="incomplete_extraction"):
                read(lambda c: extract.results(c, book))
        assert len(seen) == 4 and seen[-1] == active[1][2]
        assert account.ledger.balance(book).settled > previous.settled > 0
        assert (
            read(
                lambda c: [
                    r[0]
                    for r in c.execute(
                        "SELECT input_sha256 FROM task_calls WHERE task_id=3 ORDER BY attempt"
                    )
                ]
            )
            == seen[1:3]
        )


@pytest.mark.parametrize("outcome", ["restart", "length", "invalid", "repeat", "repair"])
def test_case_D02_active_extended_extract_preserves_unissued_tail(
    tmp_path, commission, active_evidence, monkeypatch, outcome
):
    cfg, rt, submit = commission
    (tmp_path / "files.json").write_text('["setting.txt","tail.txt"]')
    (tmp_path / "tail.txt").write_text("月。" * 26)
    book = submit(target_chars=1_500_000)["book_id"]
    limits = Limits(50, 2_000_000, 100, 4_000_000)
    policies = tuple(deepseek_policy(m, limits, limits) for m in (FLASH, PRO))
    original = Gateway._send
    calls, probes = [], []

    def observe(self, job, lease, packet, prior):
        if job.purpose == "summary":
            active_evidence(packet.compiled, packet.wire)
            if job.schema.key.mode == "extended":
                assert job.request.parent != 1
                assert job.profile.route.window == 65536
                assert (
                    job.request.payload["original"] == before[job.request.payload["batch"] - 1][2]
                )
                for wrong in (
                    replace(job.request, parent=1),
                    replace(job.request, payload=dict(job.request.payload, original="9" * 64)),
                ):
                    assert not self.authority.lookup(wrong, job.blocks[0], job.receiver, "summary")
        return original(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)

    class Tape:
        runtime = rt

        def __call__(self, raw, *, fingerprint, verified):
            assert verified and digest(raw) == fingerprint
            envelope = json.loads(raw)
            body, loc = json.loads(envelope["body"]), envelope["locator"]
            assert body["model"] == FLASH
            usage, finish = meter(350, 80), "stop"
            if envelope["context"]["purpose"] == "probe":
                probes.append(body["max_tokens"])
                value = {"章号": 1, "行动": "沈禾亲手将原账册交给许川。"}
            else:
                assert loc["card"] == "I01"
                calls.append(fingerprint)
                if loc["mode"] == "main":
                    assert body["reasoning_effort"] == "low" and body["max_tokens"] == 8192
                    value = answer(1)
                    if len(calls) > 1:
                        finish, usage = "length", meter(350, 8192)
                else:
                    assert loc["mode"] == "extended" and loc["revision"] == 2
                    assert (
                        body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in body
                    )
                    assert body["max_tokens"] == 32768
                    if outcome == "length":
                        finish, usage = "length", meter(350, 32768)
                    follow = len(calls) == 6 and outcome in ("invalid", "repeat", "repair")
                    if follow:
                        assert loc["step"] == 3
                        tag = "correction_of" if outcome == "repair" else "reread_of"
                        assert envelope["context"][tag] == calls[4]
                        assert SECOND in body["messages"][1]["content"]
                        if outcome != "repair":
                            assert "原包损坏" not in body["messages"][1]["content"]
                    value = (
                        answer(2)
                        if loc["step"] == 2 or follow
                        else dict(条目=[], 段落覆盖=[dict(段号=4, 条目序号=[])], 待回查=[])
                    )
            text = "" if finish == "length" else encode(value).decode()
            if envelope["context"]["purpose"] != "probe":
                if len(calls) == 5 and outcome == "repair":
                    text = "```json\n" + text + "\n```"
                if (
                    len(calls) == 5
                    and outcome == "invalid"
                    or len(calls) >= 5
                    and outcome == "repeat"
                ):
                    text = '{"原包损坏":'
            frame = event(FLASH, text, finish, stream=False, usage=usage)
            return (encode(frame | {"id": "synthetic" + fingerprint[:12]}),)

    def packets():
        with book_database(cfg, book) as db:
            return db.read(
                lambda c: [
                    tuple(r)
                    for r in c.execute(
                        """SELECT task_id,manifest,packet,t.revision FROM extract_batches
                JOIN tasks t USING(book_id,task_id) ORDER BY batch"""
                    )
                ]
            )

    with catalog_database(cfg) as cat:
        account = Accounting(Ledger(cat, rt), policies)

        def run(**kw):
            return story_serial.run(cfg, account, replay=Tape(), book_id=book, through="I01", **kw)

        assert run()["remaining"] == (1, 2, 3)
        initial = packets()
        for flags in ({}, {"reread_length": 2}):
            with pytest.raises(DispatchError, match="truncated"):
                run(send=True, **flags)
            rt.clock.seconds += 100
        with pytest.raises((PermissionError, ValueError)):
            run(extend_extract=2)
        run(compact_extract=2)
        before = packets()
        assert before[0] == initial[0] and before[2] == initial[2]
        with pytest.raises(DispatchError, match="truncated"):
            run(send=True)
        rt.clock.seconds += 100
        assert len(calls) == 4 and calls[3] == before[1][2]
        previous = account.ledger.balance(book)
        with pytest.raises(PermissionError):
            run(send=True, extend_extract=2)
        if outcome == "restart":
            # Crash after the first local enrollment. No probe or mixed queue may escape.
            enroll = extract.compact.enroll

            def interrupt(owner, row, **kwargs):
                if row["batch"] == 3:
                    raise RuntimeError("local_restart")
                return enroll(owner, row, **kwargs)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(extract.compact, "enroll", interrupt)
                with pytest.raises(RuntimeError, match="local_restart"):
                    run(extend_extract=2)
            assert [r[3] for r in packets()] == [1, 3, 1]
            with pytest.raises(PermissionError, match="incomplete_upgrade"):
                run(send=True)
            assert probes == [8192]
        assert run(extend_extract=2)["remaining"] == (2, 3)
        new = packets()
        assert new[0] == initial[0] and all(r[3] == 3 for r in new[1:])
        assert [r[1] for r in new] == [r[1] for r in initial]
        assert all(new[i][2] != before[i][2] for i in (1, 2))
        assert run(extend_extract=2)["remaining"] == (2, 3) and packets() == new
        assert len(calls) == 4 and previous == account.ledger.balance(book)
        if outcome == "length":
            with pytest.raises(DispatchError, match="truncated"):
                run(send=True)
            rt.clock.seconds += 100
            with pytest.raises((PermissionError, ValueError)):
                run(extend_extract=2)
            with pytest.raises((PermissionError, ValueError)):
                run(send=True, reread_extract=2)
            assert len(calls) == 5
        elif outcome == "repair":
            assert run(send=True)["stage"] == "D02"
            assert len(calls) == 7 and calls[-1] == new[2][2]
        elif outcome in ("invalid", "repeat"):
            with pytest.raises((PermissionError, ValueError)):
                run(send=True, reread_extract=2)
            with pytest.raises(DispatchError, match="schema_error") as failed:
                run(send=True)
            assert failed.value.diagnostic == "invalid_json" and len(calls) == 5
            with book_database(cfg, book) as db:
                assert db.read(
                    lambda c: tuple(
                        c.execute(
                            "SELECT status,content FROM dispatch_replies WHERE task_id=?",
                            (new[1][0],),
                        ).fetchone()
                    )
                ) == ("schema_error", None)
            with pytest.raises(PermissionError):
                run(send=True, reread_extract=3)
            with pytest.raises(PermissionError):
                run(reread_extract=2)
            if outcome == "repeat":
                for _ in range(2):
                    with pytest.raises((PermissionError, ValueError)):
                        run(send=True, reread_extract=2)
                assert len(calls) == 6 and run()["remaining"] == (2, 3)
            else:
                # Crash after acceptance, before the business write. Only restore the same reply.
                def interrupt_save(*args):
                    raise RuntimeError("extract_restart")

                with monkeypatch.context() as interrupted:
                    interrupted.setattr(extract, "save", interrupt_save)
                    with pytest.raises(RuntimeError, match="extract_restart"):
                        run(send=True, reread_extract=2)
                assert len(calls) == 6
                rt.clock.seconds += 100
                assert run(send=True, reread_extract=2)["remaining"] == (3,)
                assert len(calls) == 6 and run(send=True)["stage"] == "D02"
                assert calls[-1] == new[2][2]
                assert len(calls) == 7
        else:
            finish = extract.compact._finish

            def interrupt_parent(owner, task, batch, parent, *args):
                if parent == 1:
                    raise RuntimeError("collect_restart")
                return finish(owner, task, batch, parent, *args)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(extract.compact, "_finish", interrupt_parent)
                with pytest.raises(RuntimeError, match="collect_restart"):
                    run(send=True)
            assert len(calls) == 5 and run()["remaining"] == (3,)
            assert run(send=True)["stage"] == run()["stage"] == "D02"
            assert calls[4:] == [r[2] for r in new[1:]]
            with book_database(cfg, book) as db:
                assert len(db.read(lambda c: extract.results(c, book))) == 3
                assert (
                    db.read(
                        lambda c: c.execute("SELECT state FROM tasks WHERE task_id=1").fetchone()[0]
                    )
                    == "ready"
                )
            info = story_serial.run(cfg, account, replay=Tape(), book_id=book, through="I02")
            assert info["stage"] == "D03_pending"
        assert probes == [8192, 32768]
        assert (
            initial[2][2] not in calls and account.ledger.balance(book).settled > previous.settled
        )
