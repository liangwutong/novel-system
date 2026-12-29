"""Local filesystem bootstrap and ordered, verified SQLite migrations."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


class StorageError(RuntimeError):
    pass


def require(valid, code):
    if not valid:
        raise StorageError(code)


@dataclass(frozen=True, slots=True)
class Script:
    version: int
    filename: str
    sha256: str
    sql: str


@dataclass(frozen=True, slots=True)
class Identity:
    subject: str
    book_id: str

    @property
    def kind(self):
        return "book" if self.book_id else "catalog"


def scripts(kind):
    require(kind in ("book", "catalog"), "database_kind")
    root = Path(sys.prefix).parent / "migrations"
    pins = json.loads((root / "checksums.json").read_text())[kind]
    files = sorted((root / kind).glob("*.sql"))
    require(files and {p.name for p in files} == pins.keys(), "migration_set")
    result = []
    for i, file in enumerate(files, 1):
        require(
            re.fullmatch(f"{i:03d}_[a-z0-9_]+[.]sql", file.name) and file.resolve() == file,
            "migration_order",
        )
        raw = file.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        require(sha == pins[file.name], "migration_hash")
        result.append(Script(i, file.name, sha, raw.decode()))
    return tuple(result)


def _node(path, *, directory=False):
    st = path.lstat()
    valid = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    require(valid and st.st_uid == os.geteuid() and not st.st_mode & 0o022, "unsafe_storage")
    return st


def check_path(path, *, create=False):
    require(
        path.is_absolute()
        and ".." not in path.parts
        and path.resolve() == path
        and bool(path.name),
        "storage_path",
    )
    if create:
        missing = []
        parent = path.parent
        while not parent.exists():
            missing.append(parent)
            parent = parent.parent
        _node(parent, directory=True)
        for folder in reversed(missing):
            folder.mkdir(mode=0o700, exist_ok=True)
            _node(folder, directory=True)
            sync_dir(folder.parent)
    _node(path.parent, directory=True)
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            _node(Path(str(path) + suffix))
            require(not suffix or path.exists(), "orphan_sqlite_journal")
        except FileNotFoundError:
            continue


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _reserve(path):
    os.close(os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW, 0o600))


@contextmanager
def _startup_lock(path, timeout):
    lock = path.with_suffix(path.suffix + ".init")
    with os.fdopen(
        os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "rb"
    ) as file:
        require(os.path.samestat(_node(lock), os.fstat(file.fileno())), "storage_lock")
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                require(time.monotonic() < end, "migration_busy")
                time.sleep(0.02)
        yield


def connect(path, *, write=False, timeout=5):
    check_path(path)
    mode = "rw" if write else "ro"
    c = sqlite3.connect(
        path.as_uri() + "?mode=" + mode,
        uri=True,
        timeout=timeout,
        isolation_level=None,
        cached_statements=0,
    )
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA trusted_schema=OFF")
        c.execute("PRAGMA foreign_keys=ON")
        require(c.execute("PRAGMA foreign_keys").fetchone()[0] == 1, "foreign_keys")
        if write:
            c.execute("PRAGMA synchronous=FULL")
            require(c.execute("PRAGMA synchronous").fetchone()[0] == 2, "sqlite_sync")
        else:
            c.execute("PRAGMA query_only=ON")
        return c
    except BaseException:
        c.close()
        raise


def _apply(db, identity, steps):
    for step in steps:
        if step.version == 1:
            db.execute(
                "CREATE TABLE storage_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1),subject TEXT NOT NULL,book_id TEXT UNIQUE NOT NULL) STRICT"
            )
            db.execute(
                "INSERT INTO storage_identity VALUES(1,?,?)", (identity.subject, identity.book_id)
            )
            db.execute(
                "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,filename TEXT NOT NULL,sha256 TEXT NOT NULL,applied_at TEXT NOT NULL) STRICT"
            )
        pending = ""
        for char in step.sql.splitlines(keepends=True):
            pending += char
            if ";" in char and sqlite3.complete_statement(pending):
                db.execute(pending)
                pending = ""
        require(not pending.strip(), "incomplete_migration")
        db.execute(
            "INSERT INTO schema_migrations VALUES(?,?,?,?)",
            (step.version, step.filename, step.sha256, datetime.now(UTC).isoformat()),
        )
        db.execute(f"PRAGMA user_version={step.version}")


def _schema(conn):
    return [
        tuple(row)
        for row in conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"
        )
    ]


def integrity(conn):
    require([r[0] for r in conn.execute("PRAGMA integrity_check")] == ["ok"], "integrity_check")
    require(not conn.execute("PRAGMA foreign_key_check").fetchone(), "foreign_key_check")


def validate(conn, identity, steps):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    require(0 <= version <= len(steps), "future_database")
    if not version:
        require(not _schema(conn), "unversioned_database")
        return 0
    values = [tuple(r) for r in conn.execute("SELECT subject,book_id FROM storage_identity")]
    require(values == [(identity.subject, identity.book_id)], "wrong_identity")
    history = [
        tuple(r)
        for r in conn.execute(
            "SELECT version,filename,sha256 FROM schema_migrations ORDER BY version"
        )
    ]
    require(
        history == [(s.version, s.filename, s.sha256) for s in steps[:version]], "migration_history"
    )
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as sample:
        sample.execute("PRAGMA foreign_keys=ON")
        _apply(sample, identity, steps[:version])
        require(_schema(sample) == _schema(conn), "schema_drift")
    integrity(conn)
    return version


def _copy(src, dest):
    _reserve(dest)
    deadline = time.monotonic() + 60

    def progress(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            require(time.monotonic() < deadline, "backup_busy")

    with closing(connect(dest, write=True)) as output:
        src.backup(output, pages=256, progress=progress, sleep=0.05)
        require(
            output.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete",
            "backup_checkpoint",
        )


def verify_restore(backup, identity, steps):
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=backup.parent) as folder:
        restored = Path(folder) / "restored.sqlite3"
        with closing(connect(backup)) as saved:
            _copy(saved, restored)
        with closing(connect(restored)) as check:
            require(validate(check, identity, steps) == len(steps), "restore_version")


def backup(conn, destination, identity, steps):
    check_path(destination, create=True)
    require(not destination.exists(), "backup_exists")
    with tempfile.TemporaryDirectory(prefix=".copy-", dir=destination.parent) as folder:
        temp = Path(folder) / "snapshot"
        _copy(conn, temp)
        verify_restore(temp, identity, steps)
        with temp.open("rb") as raw:
            os.fsync(raw.fileno())
        os.link(temp, destination, follow_symlinks=False)
        temp.unlink()
        sync_dir(destination.parent)


def initialize(path, identity, timeout, min_free):
    require(sqlite3.sqlite_version_info >= (3, 51, 3), "sqlite_version")
    with closing(sqlite3.connect(":memory:")) as probe:
        probe.execute("CREATE VIRTUAL TABLE sample USING fts5(text)")
        probe.execute("INSERT INTO sample VALUES('中文')")
        require(
            probe.execute("SELECT text FROM sample WHERE sample MATCH '中文'").fetchone()
            == ("中文",),
            "fts5_probe",
        )
    steps = scripts(identity.kind)
    check_path(path, create=True)
    with _startup_lock(path, timeout):
        check_path(path)
        available = shutil.disk_usage(path.parent).free
        require(available >= min_free, "storage_full")
        if not path.exists():
            _reserve(path)
        with closing(connect(path, timeout=timeout)) as reader:
            current = validate(reader, identity, steps)
        with closing(connect(path, write=True, timeout=timeout)) as db:
            # A restored backup is in DELETE mode. Switching journals can change this
            # connection's data_version, so establish the baseline only after the switch.
            require(db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal", "sqlite_wal")
            if current and current < len(steps):
                size = (
                    db.execute("PRAGMA page_count").fetchone()[0]
                    * db.execute("PRAGMA page_size").fetchone()[0]
                )
                require(available >= min_free + size * 3, "backup_space")
                previous = db.execute("PRAGMA data_version").fetchone()[0]
                dest = path.parent / "backups" / f"{path.stem}-v{current}-{uuid.uuid4().hex}.backup"
                backup(db, dest, identity, steps[:current])
            else:
                previous = None
            if current < len(steps):
                db.execute("BEGIN IMMEDIATE")
                if previous is not None:
                    require(
                        db.execute("PRAGMA data_version").fetchone()[0] == previous,
                        "database_changed",
                    )
                require(validate(db, identity, steps) == current, "changed_version")
                _apply(db, identity, steps[current:])
                require(validate(db, identity, steps) == len(steps), "upgrade_incomplete")
                db.commit()
                sync_dir(path.parent)
    return steps, _node(path)
