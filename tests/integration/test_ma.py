"""MA handoff across a real restart, with a synthetic local check in place of D01."""

import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Domain, Kind, RecordRef, Request, Source
from novel.core.rights import Action, Catalog, Grant, Reader, Rule, Selection, Use, Window
from novel.core.runtime import Clock, LogicalKey, RandomSource, Scope
from novel.storage.commit import Change, Committer, Conflict, Consumer, Effect, deliver, pending
from novel.storage.rights import LocalLedger, LocalPackage
from novel.storage.sqlite.sources import load
from novel.workflow import graph
from novel.workflow.lease import LeaseService

pytestmark = pytest.mark.offline
START = datetime(2026, 12, 15, tzinfo=UTC)
CONDITION = "沈禾须亲手将原账册交给许川。"
TEXT = ("雾封渡口，航船停靠。\r\n" + CONDITION).encode()


def local(root):
    cfg = config.load_config(root / "replay.toml", environ={})
    assert cfg.workspace == root / "workspace/replay" and not cfg.gateway.outbound
    clock = Mock(spec=Clock)
    clock.utc_now.return_value = START
    ports = ReplayPorts(
        Scope(cfg.space, cfg.subject, cfg.fingerprint),
        clock,
        Mock(spec=RandomSource),
        lambda _: None,
    )
    return cfg, build_runtime(cfg, replay=ports)


def submit(root, cfg, rt):
    return intake.submit(
        cfg, "MA1", root / "大纲.txt", root / "附件.json", root / "交付", runtime=rt
    )


def authorized_line(cfg, db, rt):
    """Read the original submission, then give the worker only its second paragraph."""
    book = db.identity.book_id
    store = book_store(cfg, book)
    src = Source(Domain.COMMISSION, book, 1, 1)
    version = db.read(lambda c: load(c, store, src))
    assert store.read(version.original) == TEXT
    catalog = Catalog.build(book, "大纲", 1, version, ((None, 1, 1), (None, 1, 2)))
    pin = store.put(replace(src, local_id=2), Kind.ORIGINAL, catalog.to_bytes())
    bounds = Window(2, 0, 2, len(CONDITION))
    use = Use(cfg.subject, book, "本地交接", Action.READ)
    permission = Grant(
        "ma-local",
        1,
        catalog.fingerprint,
        cfg.subject,
        book,
        use.purpose,
        START,
        START + timedelta(hours=1),
        sha256(b"MA fixture: local reading only").hexdigest(),
        (Rule(Action.READ, bounds),),
    )
    ledger = LocalLedger(cfg.workspace / "grants")
    ledger.issue(permission)
    reader = Reader(LocalPackage(store.root, (pin,)), ledger, cfg.subject, book, rt.clock.utc_now)
    reading = reader.prepare(use, (Selection(permission, bounds),))
    (line,) = reading.citations
    assert version.verify(line) == CONDITION
    return reader, reading


def test_case_MA_resume_intake_and_transfer_original_task(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setattr(config, "_project_root", lambda: root)
    (root / "replay.toml").write_text('space="replay"')
    (root / "大纲.txt").write_bytes(TEXT)
    (root / "附件.json").write_text("[]")
    assert not (root / "workspace").exists()
    stopped = subprocess.run(
        [sys.executable, "-I", "-B", __file__, str(root)], timeout=20, check=False
    )
    assert stopped.returncode == 85
    cfg, rt = local(root)
    rt.clock.utc_now.return_value = START + timedelta(seconds=1)
    with catalog_database(cfg) as catalog:
        (book,) = catalog.read(
            lambda c: tuple(r[0] for r in c.execute("SELECT book_id FROM reservations"))
        )
        assert not catalog.read(lambda c: c.execute("SELECT 1 FROM confirmations").fetchone())
    with book_database(cfg, book) as db:
        (original,) = db.read(lambda c: tuple(dict(r) for r in c.execute("SELECT * FROM receipts")))
        assert original["operation"] == "accept"

    answer = submit(root, cfg, rt)
    assert (answer["book_id"], answer["receipt_id"]) == (book, str(original["receipt_id"]))
    (root / "大纲.txt").write_bytes(TEXT.replace("沈".encode(), "李".encode()))
    with pytest.raises(intake.IntakeError, match="changed_submission"):
        submit(root, cfg, rt)
    foreign = replace(cfg, _identity=(cfg.space, os.geteuid() + 1))
    with pytest.raises(intake.IntakeError, match="not_found"):
        intake.status(foreign, book)
    assert intake.resume(cfg, book, runtime=rt)["status"] == "ready"

    with book_database(cfg, book) as db:
        assert db.read(lambda c: dict(c.execute("SELECT * FROM receipts").fetchone())) == original
        reader, reading = authorized_line(cfg, db, rt)
        service = LeaseService(db, rt)
        (first,) = service.recover().tasks
        assert first.action == "execute" and first.resume_when is None
        # Exercise the same wait/resume boundary with a controlled resource interruption.
        db.write(lambda c: graph.block(c, book, first.task_id, "test_wait", "fixture"))
        (blocked,) = service.recover().tasks
        assert blocked.action == "blocked" and blocked.resume_when == "fixture"
        db.write(lambda c: graph.resume(c, book, first.task_id, blocked.resume_when))
        key = LogicalKey(book + ".task", "MA1", "root", "fixture_read", "main", 1)
        a = service.claim(first.task_id, "甲", key)
        request = Request(
            book,
            first.run_id,
            first.task_id,
            "proof",
            Committer(db, rt).current(),
            {"local_reading": reading.fingerprint},
        )
        call = service.begin(
            a, "local1", request.fingerprint, "fixture", START + timedelta(minutes=5)
        )
        service.sent(a, call)

    rt.clock.utc_now.return_value = a.until
    with book_database(cfg, book) as db:
        service = LeaseService(db, rt)
        (handoff,) = service.recover().ready
        assert handoff.action == "reconcile" and handoff.call == call
        b = service.claim(handoff.task_id, "乙", key)
        assert b.fence > a.fence
        assert not service.receive(a, call, "late")
        committer = Committer(db, rt)

        def write(c, current):
            task = graph.current(c, book, first.task_id)
            assert task["result_ref"] == reading.fingerprint
            graph.approve(c, book, first.task_id)
            return Change(
                current,
                (RecordRef(book, "task", first.task_id, task["revision"]),),
                effects=(Effect("fixture", reading.fingerprint),),
            )

        def commit(authority):
            return committer.apply(
                "fixture_read", request, guard=service.guard(authority, request), write=write
            )

        with pytest.raises(Conflict, match="lost_execution"):
            commit(a)
        fresh = reader.recheck(reading, request.payload["local_reading"], reading.use)
        assert service.reconcile(b, handoff.call, fresh.fingerprint)
        receipt = commit(b)
        assert commit(b) == receipt
        (job,) = pending(db)
        assert (job.receipt_id, job.ref) == (receipt.receipt_id, fresh.fingerprint)
        receiver = Mock(spec=Consumer)
        receiver.lookup.return_value = None

        def local_ack(delivery):
            with (root / "read.ok").open("x") as proof:
                proof.write(delivery.ref)
            return "local-ack"

        receiver.apply_once.side_effect = local_ack
        assert deliver(db, job.id, receiver) == "local-ack"

    with book_database(cfg, book) as db:
        assert deliver(db, job.id, receiver) == "local-ack"
        receiver.apply_once.assert_called_once_with(job)
        assert (root / "read.ok").read_text() == reading.fingerprint
        recovered = LeaseService(db, rt).recover()
        assert len(recovered.tasks) == 1 and recovered.tasks[0].action == "done"
        assert not recovered.ready and not recovered.pending
        assert [r.operation for r in recovered.receipts] == ["accept", "fixture_read"]
    assert intake.status(cfg, book)["last_chapter"] == 0
    assert not (root / "交付").exists()


if __name__ == "__main__":
    base = Path(sys.argv[1]).resolve()
    with (
        patch.object(config, "_project_root", lambda: base),
        patch.object(intake, "_confirm", side_effect=lambda *args: os._exit(85)),
    ):
        submit(base, *local(base))
