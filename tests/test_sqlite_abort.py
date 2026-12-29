"""U04. Keep a real failed call alive, including its unconsumed cursor."""

import pytest

from novel.storage.sqlite import Database

pytestmark = pytest.mark.offline


def test_case_U04_rejection_releases_writer_with_live_exception_and_cursor(tmp_path):
    with Database(tmp_path / "catalog.db", subject="test", timeout=0.1) as db:

        def failed(c):
            rows = c.execute("SELECT 1 UNION ALL SELECT 2")
            assert rows.fetchone()[0] == 1
            raise PermissionError("not_allowed")

        with pytest.raises(PermissionError) as retained:
            db.write(failed)
        assert db.write(lambda c: c.execute("SELECT 3").fetchone()[0]) == 3
        assert str(retained.value) == "not_allowed"
