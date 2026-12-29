"""U05. Kill the writer without unwinding Python or closing the WAL connection."""

import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.runtime import Phase, Scope
from novel.storage.sqlite import Database

pytestmark = pytest.mark.offline
BOOK = "书甲"
ORIGIN = Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0)
REQUEST = Request(BOOK, "run1", 1, "request1", ORIGIN, {"outline": "甲交账册"})
NEXT = replace(ORIGIN, snapshot_id="s1", commission=1)
OUTPUT = RecordRef(BOOK, "index", 2, 1)
EXIT = 87


class Replay:
    algorithm = "fixed-u05"

    def utc_now(self):
        return datetime(2026, 12, 15, tzinfo=UTC)

    def monotonic_ns(self):
        return 0

    def sample(self, key, purpose, ordinal, limit):
        return 0


def runtime(arrive):
    cfg = load_config(Path(__file__).resolve().parents[1] / "config/replay.toml", environ={})
    scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
    fixed = Replay()
    return build_runtime(cfg, replay=ReplayPorts(scope, fixed, fixed, arrive))


def write(c, current):
    from novel.storage.commit import Change, Effect

    assert current == ORIGIN
    c.execute(
        "INSERT INTO index_watermarks(book_id,index_name,snapshot_id) VALUES (?, 'fts', 'origin')",
        (BOOK,),
    )
    return Change(
        versions=NEXT,
        outputs=(OUTPUT,),
        mapping=((1, 2),),
        successors=(2,),
        effects=(Effect("index", "ref1"),),
    )


def crash(path, stop):
    from novel.storage.commit import Committer

    wrote = False

    def observed_write(c, current):
        nonlocal wrote
        result = write(c, current)
        wrote = True
        return result

    def arrive(event):
        if event.phase == stop:
            assert wrote
            os._exit(EXIT)

    rt = runtime(arrive)
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        Committer(db, rt).accept(REQUEST, reserved_book=BOOK, write=observed_write)


def state(c):
    def rows(sql):
        return [tuple(row) for row in c.execute(sql)]

    return {
        "snapshots": rows("SELECT snapshot_id,commission FROM book_snapshots ORDER BY snapshot_id"),
        "head": rows("SELECT book_id,snapshot_id FROM book_head"),
        "result": rows("SELECT book_id,index_name,snapshot_id FROM index_watermarks"),
        "receipts": rows(
            "SELECT CAST(receipt_id AS TEXT), request_id, expected, previous, actual FROM receipts"
        ),
        "successors": rows("SELECT task_id FROM successors"),
        "outbox": rows("SELECT kind, ref, ack FROM outbox"),
    }


@pytest.mark.parametrize("stop", [Phase.AFTER_WRITE, Phase.BEFORE_COMMIT, Phase.AFTER_COMMIT])
def test_case_U05_process_loss_and_retry(tmp_path, stop):
    path = tmp_path / "book.sqlite3"
    child = subprocess.run(
        [sys.executable, "-I", "-B", __file__, str(path), stop.value], timeout=15, check=False
    )
    assert child.returncode == EXIT

    from novel.storage.commit import Committer

    def forbidden(*_):
        pytest.fail("an accepted operation must not run the business writer again")

    rt = runtime(lambda event: None)
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        before = db.read(state)
        committed = stop == Phase.AFTER_COMMIT
        if not committed:
            assert not any(before.values())
        service = Committer(db, rt)
        receipt = service.accept(
            REQUEST, reserved_book=BOOK, write=forbidden if committed else write
        )
        assert receipt.actual == NEXT
        assert receipt.outputs == (OUTPUT,)
        assert receipt.mapping == ((1, 2),)
        assert receipt.successors == (2,)
        after = db.read(state)
        if committed:
            assert before == after
        assert after == {
            "snapshots": [("origin", 0), ("s1", 1)],
            "head": [(BOOK, "s1")],
            "result": [(BOOK, "fts", "origin")],
            "receipts": [(receipt.receipt_id, REQUEST.request_id, "origin", "origin", "s1")],
            "successors": [(2,)],
            "outbox": [("index", "ref1", None)],
        }


if __name__ == "__main__":
    crash(Path(sys.argv[1]), Phase(sys.argv[2]))
