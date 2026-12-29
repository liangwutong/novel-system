"""U10. Preserve discovery and failures across selected task groups."""

import json
import os
import subprocess
import sys

import pytest

from tests.test_offline_acceptance import discover
from tests.test_offline_acceptance import folder as folder

pytestmark = pytest.mark.offline


def grouped(folder):
    script = """
import json, sys
from pathlib import Path
from ops.tasks.offline import suite
try:
    report = suite(("U01","U02"), Path(sys.argv[1]))
except ValueError:
    report = None
print(json.dumps(report))
"""
    process = subprocess.run(
        [sys.executable, "-B", "-c", script, str(folder)],
        env=dict(
            PATH=os.defpath,
            HOME=str(folder),
            TMPDIR=str(folder),
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            UV_OFFLINE="1",
        ),
        check=True,
        timeout=25,
        text=True,
        capture_output=True,
    )
    return json.loads(process.stdout.splitlines()[-1])


def test_case_U10_group_matches_single_runs_including_methods_and_files(folder):
    (folder / "test_more.py").write_text("""
import pytest
@pytest.mark.offline
class TestAnother:
    @pytest.mark.parametrize("v", [1, 2], ids=["case_U01_other", "two"])
    def test_case_U02_parameter(self, v):
        assert v > 0
    def test_case_U01_more(self): pass
    def test_case_U03_excluded(self): assert False
""")
    report = grouped(folder)
    assert report["passed"] == 4
    for key in ("U01", "U02"):
        assert report["groups"][key] == discover(folder, key)


@pytest.mark.parametrize(
    "other",
    [
        "",
        "@pytest.mark.live\ndef test_case_U02_other(): pass",
        "@pytest.mark.load\ndef test_case_U02_other(): pass",
        "@pytest.mark.offline\ndef test_case_U02_other(): pytest.skip()",
    ],
)
def test_case_U10_group_rejects_missing_wrong_kind_or_skipped_member(folder, other):
    (folder / "test_more.py").write_text("import pytest\n" + other)
    assert grouped(folder) is None
