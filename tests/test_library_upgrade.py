import hashlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline


def test_case_C01_append_only_schema_installation(monkeypatch):
    from ops.library import prepare

    first = Path(prepare.__file__).with_name("001.sql").read_bytes()
    initial = "1|" + hashlib.sha256(first).hexdigest()
    scripts = prepare.scripts()
    assert len(scripts) >= 2
    calls = []
    monkeypatch.setattr(
        prepare, "sql", lambda s: initial if s.startswith("SELECT") else calls.append(s)
    )
    prepare.migrate()
    assert len(calls) == len(scripts) - 1
    assert all(
        cmd.startswith("BEGIN;")
        and cmd.endswith("COMMIT;")
        and "ALTER ROLE" not in cmd
        and "CREATE SCHEMA archive" not in cmd
        for cmd in calls
    )
    for history in ("1|" + "0" * 64, initial + "\n3|" + "0" * 64, ""):
        monkeypatch.setattr(
            prepare,
            "sql",
            lambda s, old=history: (
                old if s.startswith("SELECT") else pytest.fail("schema mismatch must not write")
            ),
        )
        with pytest.raises(ValueError, match="migration"):
            prepare.migrate()
