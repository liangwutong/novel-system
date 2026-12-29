"""A restored rollback-journal backup can be upgraded, unless another writer intervenes."""

import sqlite3
from contextlib import closing

import pytest

from novel.storage.sqlite import StorageError, migration
from tests.test_sqlite import add, start, total

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("concurrent", [False, True])
def test_case_U04_restore_before_upgrade_keeps_concurrent_write_guard(
    tmp_path, monkeypatch, concurrent
):
    scripts = migration.scripts("book")
    restored = tmp_path / "restore.sqlite3"
    with monkeypatch.context() as m:
        m.setattr(migration, "scripts", lambda kind: scripts[:1])
        with start(tmp_path / "source.sqlite3") as db:
            db.write(add)
            db.backup(restored)
    if concurrent:
        backup = migration.backup

        def race(*args):
            backup(*args)
            with closing(sqlite3.connect(restored)) as c:
                add(c, 1)
                c.commit()

        with monkeypatch.context() as m:
            m.setattr(migration, "backup", race)
            with pytest.raises(StorageError, match="database_changed"):
                start(restored)
        with closing(sqlite3.connect(restored)) as c:
            assert c.execute("pragma user_version").fetchone()[0] == 1
    with start(restored) as db:
        assert db.read(total) == 1 + int(concurrent)
