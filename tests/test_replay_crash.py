"""E10. Restart with no live objects from the process that held the lock."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from novel.bootstrap import config
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import Domain, Request, Versions
from novel.core.runtime import Scope
from novel.storage.commit import Conflict
from novel.workflow.lease import LeaseService
from tests.test_lease import Clock
from tests.test_review_flow import DONE

pytestmark = pytest.mark.offline


def _interrupt(path, point, code):
    child = Path(__file__).parent / "fixtures/E10/interrupt.py"
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            "--basetemp",
            str(path),
            str(child),
        ],
        env=dict(os.environ, E10_INTERRUPT=point),
        timeout=120,
        check=False,
    )
    assert proc.returncode == code
    return json.loads((path / "origin.json").read_text())


def _audit(c, committed, calls):
    assert not c.execute("PRAGMA foreign_key_check").fetchall()
    assert c.execute("SELECT count(*) FROM task_calls").fetchone()[0] == calls > 0
    assert [r[0] for r in c.execute("SELECT state FROM terminal_permits")] == [
        "consumed" if committed else "active"
    ]
    for table in ("chapters", "chapter_events", "chapter_locks", "chapter_duty_events"):
        assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == int(committed)
    for query in (
        "sources WHERE domain='final'",
        "receipts WHERE operation='lock'",
        "outbox WHERE kind='chapter_index' AND ack IS NULL",
    ):
        assert c.execute(f"SELECT count(*) FROM {query}").fetchone()[0] == int(committed)
    assert bool(c.execute("SELECT 1 FROM chapter_event_spans").fetchone()) == committed


@pytest.mark.parametrize(("point", "code"), [("text", 81), ("events", 82), ("commit", 83)])
def test_case_E10_reopen_real_process_loss_at_lock(tmp_path, monkeypatch, point, code):
    path = tmp_path / "worker"
    folder, book, seconds, calls = _interrupt(path, point, code)
    root = (path / folder).resolve()
    monkeypatch.setattr(config, "_project_root", lambda: root)
    cfg = config.load_config(root / "run.toml", base=root / "base.toml", environ={})
    clock = Clock(seconds + 91)
    ports = ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit)
    with book_database(cfg, book) as db:
        db.read(lambda c: _audit(c, point == "commit", calls))
        req = db.read(
            lambda c: Request.from_bytes(
                c.execute("SELECT request FROM chapter_preflights").fetchone()[0]
            )
        )
        from novel.memory.replay import Replay

        service = LeaseService(db, build_runtime(cfg, replay=ports))
        replay = Replay(service, book_store(cfg, book))
        state = replay.resume()
        if point != "commit":
            assert state.snapshot == req.expected and not state.frames
            assert state.stage == "lock" and state.task == req.task_id
            assert replay.lookup(req) is state.receipt is None
        else:
            receipt = replay.lookup(req)
            assert receipt and state.receipt == receipt and state.snapshot == receipt.actual
            assert state.stage == "F05" and (state.task,) == receipt.successors
            assert len(state.frames) == 1
            assert [d.kind for d in state.pending if d.receipt_id == receipt.receipt_id] == [
                "chapter_index"
            ]
            with pytest.raises(Conflict, match="changed_input"):
                replay.lookup(replace(req, payload=dict(req.payload, changes="0" * 64)))
            current = replay.project(state.snapshot).view
            assert current.amount("实体2", "持有", "实体3") == 1
            assert current.amount("实体2", "持有", "实体1") == 0
            (event,) = current.events.values()
            assert event.source.source.domain is Domain.FINAL and event.source.quote == DONE
            opening = db.read(
                lambda c: Versions(
                    **c.execute(
                        """SELECT s.* FROM book_snapshots s JOIN receipts r
                   ON r.book_id=s.book_id AND r.actual=s.snapshot_id WHERE r.operation='opening'"""
                    ).fetchone()
                )
            )
            old = replay.project(opening).view
            assert not old.events and old.amount("实体2", "持有", "实体3") == 0
            assert replay.resume().receipt == receipt
        db.read(lambda c: _audit(c, point == "commit", calls))
