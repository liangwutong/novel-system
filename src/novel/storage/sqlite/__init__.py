"""Local book/catalog transactions. One synchronous write queue per open database."""

import math
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from contextvars import copy_context
from functools import partial
from pathlib import Path

from .migration import Identity, StorageError, backup, check_path, connect, initialize, require

__all__ = ["Database", "StorageError"]


def _authorize(conn, action, table, value, database, source):
    """Business SQL may inspect settings but cannot migrate, attach, or end a transaction."""
    # ON CONFLICT ROLLBACK can end the transaction before a callback finishes.
    if not conn.in_transaction:
        return sqlite3.SQLITE_DENY
    if action in (
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    ):
        return sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if database == "main" and table.lower() not in (
            "storage_identity",
            "schema_migrations",
            "sqlite_master",
        ):
            return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        name = table.lower()
        if name in ("table_info", "table_xinfo", "index_list", "index_info", "foreign_key_list"):
            return sqlite3.SQLITE_OK
        if value is None and name in (
            "foreign_keys",
            "journal_mode",
            "query_only",
            "synchronous",
            "user_version",
            "foreign_key_check",
            "integrity_check",
            "quick_check",
        ):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


class Database:
    def __init__(
        self,
        path: Path,
        *,
        subject: str,
        book_id: str | None = None,
        timeout=5,
        min_free=64 * 1024**2,
    ):
        require(
            isinstance(path, Path) and isinstance(subject, str) and subject.strip(),
            "storage_identity",
        )
        require(book_id is None or (isinstance(book_id, str) and book_id.strip()), "book_id")
        require(
            type(min_free) is int
            and min_free >= 0
            and type(timeout) in (int, float)
            and 0 <= timeout <= 2_147_483
            and math.isfinite(timeout),
            "storage_limits",
        )
        self.identity = Identity(subject, book_id or "")
        self.path = path
        self._timeout = timeout
        try:
            self._steps, self._stat = initialize(path, self.identity, timeout, min_free)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError):
            raise StorageError("database_initialization") from None
        self._local = threading.local()
        self._closed = False
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="novel-sqlite")

    def _available(self):
        require(not self._closed, "database_closed")
        require(not getattr(self._local, "busy", False), "database_reentry")

    def _check_file(self):
        try:
            check_path(self.path)
            require(os.path.samestat(self._stat, self.path.lstat()), "database_replaced")
        except OSError:
            raise StorageError("database_unavailable") from None

    @contextmanager
    def _transaction(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        self._check_file()
        try:
            conn = connect(self.path, write=write, timeout=self._timeout)
        except (OSError, sqlite3.Error):
            raise StorageError("database_unavailable") from None
        with closing(conn):
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                require(version == len(self._steps), "database_version")
                identity = conn.execute(
                    "SELECT subject, book_id FROM storage_identity WHERE singleton=1"
                ).fetchone()
                require(
                    identity is not None
                    and tuple(identity) == (self.identity.subject, self.identity.book_id),
                    "wrong_identity",
                )
            except sqlite3.Error:
                raise StorageError("transaction_unavailable") from None
            self._check_file()
            try:
                yield conn
                if write:
                    require(conn.in_transaction, "transaction_ended")
                    self._check_file()
                    conn.commit()
            finally:
                # A traceback may keep a cursor alive after close(). End the lock now.
                if conn.in_transaction:
                    conn.rollback()

    def _run[T](self, callback: Callable[[sqlite3.Connection], T], write: bool) -> T:
        with self._transaction(write=write) as conn:
            self._local.busy = True
            try:
                conn.set_authorizer(partial(_authorize, conn))
                result = callback(conn)
                require(
                    not isinstance(
                        result, (sqlite3.Connection, sqlite3.Cursor, sqlite3.Blob, Iterator)
                    ),
                    "unconsumed_result",
                )
                return result
            finally:
                self._local.busy = False
                conn.set_authorizer(None)

    def _submit(self, callback, *args):
        self._available()
        try:
            future = self._writer.submit(copy_context().run, callback, *args)
        except RuntimeError:
            raise StorageError("database_closed") from None
        return future.result()

    def write[T](self, callback: Callable[[sqlite3.Connection], T]) -> T:
        return self._submit(self._run, callback, True)

    def read[T](self, callback: Callable[[sqlite3.Connection], T]) -> T:
        self._available()
        return self._run(callback, False)

    def backup(self, destination: Path) -> None:
        def copy():
            with self._transaction(write=False) as conn:
                backup(conn, destination, self.identity, self._steps)

        self._submit(copy)

    def close(self) -> None:
        require(not getattr(self._local, "busy", False), "database_reentry")
        self._closed = True
        self._writer.shutdown(wait=True)

    def __enter__(self):
        self._available()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
