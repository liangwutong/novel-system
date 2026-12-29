"""Populated migration. An old accepted review and its exact draft must still be readable."""

import sqlite3
from contextlib import closing

import pytest

from novel.storage.sqlite import Database, migration
from novel.verify import review
from tests import test_review_flow as flow
from tests.test_review_flow import approved as approved
from tests.test_review_flow import assigned as assigned
from tests.test_review_flow import base as base
from tests.test_review_flow import comparison_for as comparison_for
from tests.test_review_flow import end as end
from tests.test_review_flow import fixture as fixture
from tests.test_review_flow import opened as opened
from tests.test_review_flow import planned as planned
from tests.test_review_flow import ready as ready
from tests.test_review_flow import released as released
from tests.test_review_flow import source as source

pytestmark = pytest.mark.offline


def test_case_E05_upgrade_with_extract_and_review_receipts(approved, monkeypatch, tmp_path):
    _, (_, svc, store, _), snapshot, plan = approved
    flow.setup_review(approved, flow.DONE)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    original = flow.audit(approved).result()
    populated = tmp_path / "source.db"
    svc.db.backup(populated)
    backup = tmp_path / "before-revision.db"
    # Construct the old fixture with its real schema. No application run against a past schema.
    scripts = migration.scripts("book")[:40]
    options = dict(subject=svc.db.identity.subject, book_id=svc.book)
    with monkeypatch.context() as temp:
        temp.setattr(migration, "scripts", lambda kind: scripts)
        with Database(backup, **options) as old:
            assert old.read(lambda c: c.execute("pragma user_version").fetchone()[0]) == 40
    with closing(sqlite3.connect(backup)) as c:
        c.execute("pragma journal_mode=delete")
        c.execute("ATTACH DATABASE ? AS sample", (str(populated),))
        tables = c.execute("""SELECT name FROM main.sqlite_schema WHERE type='table'
            AND name NOT IN ('schema_migrations','storage_identity') AND name NOT LIKE 'sqlite_%'""").fetchall()
        for (name,) in tables:
            assert name.isidentifier()
            c.execute(f'INSERT INTO main."{name}" SELECT * FROM sample."{name}"')
        c.commit()
        assert not c.execute("pragma main.foreign_key_check").fetchall()
    with Database(backup, **options) as db:
        assert db.read(lambda c: c.execute("pragma user_version").fetchone()[0]) >= 41
        assert not db.read(lambda c: c.execute("pragma foreign_key_check").fetchall())
        assert db.read(lambda c: review.results(c, store, snapshot, plan.task)) == original
