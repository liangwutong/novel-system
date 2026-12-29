"""Real on-disk migrations, worker transactions, restart and denial boundaries."""

import hashlib
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from novel.storage.sqlite import Database, StorageError, migration

pytestmark = pytest.mark.offline


@pytest.fixture
def path(tmp_path):
    return tmp_path / "local" / "book.sqlite3"


def start(path, *, owner="dev:1", book="书1", **opts):
    return Database(path, subject=owner, book_id=book, **opts)


def add(conn, n=0, book="书1"):
    conn.execute(
        "INSERT INTO book_snapshots(book_id,snapshot_id,commission,last_chapter,memory,plan,instruction,permission,service) VALUES(?,?,1,0,0,0,0,0,1)",
        (book, f"s{n}"),
    )


def total(conn):
    return conn.execute("SELECT count(*) FROM book_snapshots").fetchone()[0]


def verify(conn):
    assert conn.execute("pragma foreign_keys").fetchone()[0] == 1
    assert conn.execute("pragma journal_mode").fetchone()[0] == "wal"
    return conn.execute("pragma synchronous").fetchone()[0]


def test_case_U04_setup_and_readonly(path):
    with start(path) as db:
        assert db.write(verify) == 2
        assert db.read(verify) >= 1
        assert db.read(lambda c: c.execute("PRAGMA query_only").fetchone()[0]) == 1
        with pytest.raises(sqlite3.DatabaseError):
            db.read(add)
        db.write(add)
        with pytest.raises(sqlite3.IntegrityError):
            db.write(lambda c: add(c, 2, "其他书"))
        assert db.read(total) == 1
    with start(path) as db:
        assert db.read(total) == 1
        assert not list(path.parent.rglob("*.backup"))
    for opts in [{"owner": "foreign"}, {"book": "别书"}, {"book": None}]:
        with pytest.raises(StorageError):
            start(path, **opts)
    with pytest.raises(StorageError):
        db.write(add)


def test_case_U04_catalog(tmp_path):
    with start(tmp_path / "catalog.sqlite3", book=None) as db:
        db.write(
            lambda conn: (
                conn.execute(
                    "INSERT INTO reservations(subject,request_id,input_sha256,book_id) VALUES(?,?,?,?)",
                    ("dev:1", "R", "a" * 64, "书1"),
                ).rowcount
            )
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.write(
                lambda conn: (
                    conn.execute(
                        "INSERT INTO confirmations(subject,request_id,input_sha256,book_id,receipt_id) VALUES(?,?,?,?,?)",
                        ("dev:1", "R", "b" * 64, "书1", "C1"),
                    ).rowcount
                )
            )


def test_case_U04_queue_and_rollback(path):
    with start(path) as db:

        def abort(c):
            add(c, 100)
            raise LookupError

        with pytest.raises(LookupError):
            db.write(abort)
        with pytest.raises(StorageError):
            db.write(lambda _: db.write(add))
        with pytest.raises(sqlite3.DatabaseError):
            db.write(lambda c: c.commit())
        with pytest.raises(sqlite3.DatabaseError):
            db.write(lambda c: c.execute("UPDATE storage_identity SET subject='wrong'"))
        with pytest.raises(StorageError):
            db.write(lambda c: c.execute("SELECT 1"))

        def one(i):
            def operation(c):
                add(c, i)
                return threading.get_ident()

            return db.write(operation)

        with ThreadPoolExecutor(max_workers=8) as workers:
            assert len(set(workers.map(one, range(30)))) == 1
        assert db.read(total) == 30


def test_case_U04_reader_during_write(path):
    started, release = threading.Event(), threading.Event()

    def update(c):
        add(c)
        started.set()
        assert release.wait(5)

    with start(path) as db, ThreadPoolExecutor(1) as workers:
        future = workers.submit(db.write, update)
        assert started.wait(5)
        try:
            assert db.read(total) == 0
        finally:
            release.set()
        future.result()
        assert db.read(total) == 1


def test_case_U04_backup_and_restore(path, tmp_path):
    copy = tmp_path / "mirror" / "copy.sqlite3"
    with start(path) as db:
        db.write(add)
        db.backup(copy)
        db.write(lambda c: add(c, 1))
        assert db.read(total) == 2
        with pytest.raises(StorageError):
            db.backup(copy)
    with start(copy) as db:
        assert db.read(total) == 1


def test_case_U04_upgrade(path, monkeypatch):
    scripts = migration.scripts("book")
    with monkeypatch.context() as m:
        m.setattr(migration, "scripts", lambda k: scripts[:1])
        with start(path) as db:
            db.write(add)
    with start(path) as db:
        assert db.read(total) == 1
        assert db.read(
            lambda c: c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0]
        ) == len(scripts)
        upgraded = db.read(schema)
    backups = list(path.parent.rglob("*.backup"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("pragma user_version").fetchone()[0] == 1
        assert total(conn) == 1
    with start(path.parent / "empty.sqlite3") as db:
        assert upgraded == db.read(schema)


def schema(c):
    return [
        tuple(r)
        for r in c.execute(
            "SELECT type,name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]


@pytest.mark.parametrize(
    "damage",
    [
        "PRAGMA user_version=9999",
        "UPDATE schema_migrations SET sha256=printf('%064d',0) WHERE version=1",
        "DROP TABLE source_paragraphs",
    ],
)
def test_case_U04_incompatible(path, damage):
    with start(path) as db:
        db.write(add)
    with sqlite3.connect(path, isolation_level=None) as c:
        c.execute(damage)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    before = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(StorageError):
        start(path)
    assert before == hashlib.sha256(path.read_bytes()).digest()


def test_case_U04_bad_restore_blocks_upgrade(path, monkeypatch):
    scripts = migration.scripts("book")
    with monkeypatch.context() as m:
        m.setattr(migration, "scripts", lambda k: scripts[:1])
        with start(path) as db:
            db.write(add)

    def broken(*args, **kwargs):
        raise StorageError("injected")

    monkeypatch.setattr(migration, "verify_restore", broken)
    with pytest.raises(StorageError):
        start(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("pragma user_version").fetchone()[0] == 1 and total(conn) == 1


def test_case_U04_database_alias(path, tmp_path):
    with start(path) as db:
        db.write(add)
    for kind in ("hard", "link"):
        other = tmp_path / (kind + ".sqlite3")
        if kind == "hard":
            os.link(path, other)
        else:
            other.symlink_to(path)
        with pytest.raises(StorageError):
            start(other)


@pytest.mark.parametrize("committed", [True, False])
def test_case_U04_process_restart(path, committed):
    code = """
from novel.storage.sqlite import Database
from pathlib import Path
import sys,os
db=Database(Path(sys.argv[1]),subject="dev:1",book_id="书1")
def write(c):
    c.execute("INSERT INTO book_snapshots(book_id,snapshot_id,commission,last_chapter,memory,plan,instruction,permission,service) VALUES('书1','s0',1,0,0,0,0,0,1)")
    if sys.argv[2]=='no':
        os._exit(87)
db.write(write)
os._exit(87)
"""
    p = subprocess.run(
        [sys.executable, "-I", "-c", code, str(path), "yes" if committed else "no"],
        timeout=12,
        check=False,
    )
    assert p.returncode == 87
    with start(path) as db:
        assert db.read(total) == int(committed)


def test_case_U04_stops_after_automatic_rollback(path):
    def interrupted(c):
        add(c, 1)
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT OR ROLLBACK INTO book_head(book_id,snapshot_id) VALUES(NULL,'s1')")
        assert not c.in_transaction
        add(c, 2)  # Without a guard this would silently commit outside the transaction.

    with start(path) as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.write(interrupted)
        assert db.read(total) == 0


def test_case_U04_changed_script_on_disk(path, tmp_path, monkeypatch):
    import shutil

    with start(path) as db:
        db.write(add)
    baseline = path.read_bytes()
    source = Path(sys.prefix).parent / "migrations"
    copied = shutil.copytree(source, tmp_path / "migrations")
    target = next((copied / "book").glob("001_*.sql"))
    target.write_bytes(target.read_bytes() + b"\n-- unexpected edit\n")
    monkeypatch.setattr(sys, "prefix", str(tmp_path / ".venv"))
    with pytest.raises(StorageError, match="migration_hash"):
        start(path)
    assert path.read_bytes() == baseline


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_case_U04_stale_sidecars(path, suffix):
    path.parent.mkdir()
    journal = Path(str(path) + suffix)
    journal.write_bytes(b"orphan")
    with pytest.raises(StorageError, match="orphan"):
        start(path)
    assert not path.exists() and journal.read_bytes() == b"orphan"
