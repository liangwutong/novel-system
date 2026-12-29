"""Control cases for full discovery and offline-only execution in U10."""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.offline


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\naddopts = --strict-markers\nmarkers =\n    offline\n    live\n    load\n"
    )
    (tmp_path / "test_first.py").write_text(
        "import pytest\n@pytest.mark.offline\ndef test_case_U01_first(): assert True\n"
    )
    return tmp_path


def discover(folder, key="U01"):
    # Keep pytest's module cache and configuration separate from the enclosing suite.
    command = """
import json, sys
from pathlib import Path
from ops.tasks.offline import suite
try:
    report = suite(sys.argv[1] or None, Path(sys.argv[2]))
except ValueError:
    report = None
print(json.dumps(report))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", command, key or "", str(folder)],
        env={
            "PATH": os.defpath,
            "TMPDIR": str(folder),
            "HOME": str(folder),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "UV_OFFLINE": "1",
        },
        text=True,
        capture_output=True,
        timeout=25,
        check=True,
    )
    return json.loads(result.stdout.splitlines()[-1])


def test_case_U10_discover_all_matching_functions_and_methods(folder):
    (folder / "more").mkdir()
    (folder / "more/test_second.py").write_text(
        """import pytest
pytestmark = pytest.mark.offline

class TestOther:
    @pytest.mark.parametrize("v", [1, 2])
    def test_case_U01_method(self, v):
        assert v > 0

def test_case_U010_different():
    assert False

@pytest.mark.parametrize("v", [0], ids=["case_U01_not_a_function"])
def test_case_U02_other(v):
    assert False
"""
    )
    report = discover(folder)
    assert report["passed"] == len(set(report["tests"])) == 3
    assert set(report["files"]) == {"test_first.py", "more/test_second.py"}


@pytest.mark.parametrize(
    "marks",
    ["", "@pytest.mark.live", "@pytest.mark.load", "@pytest.mark.offline\n@pytest.mark.live"],
)
def test_case_U10_wrong_category_rejects_whole_task_before_run(folder, marks):
    signal = folder / "ran"
    (folder / "test_second.py").write_text(
        f"import pytest\nfrom pathlib import Path\n{marks}\n"
        f"def test_case_U01_second(): Path({str(signal)!r}).touch()\n"
    )
    assert discover(folder) is None
    assert not signal.exists()


@pytest.mark.parametrize(
    "second",
    [
        "def test_case_U01_second(): assert False",
        "def test_case_U01_second(): pytest.skip('missing fixture')",
        "pytest.skip('missing module', allow_module_level=True)\n"
        "def test_case_U01_second(): assert False",
        "raise RuntimeError('broken import')",
    ],
)
def test_case_U10_second_file_cannot_silently_disappear(folder, second):
    (folder / "test_second.py").write_text(
        f"import pytest\npytestmark = pytest.mark.offline\n{second}\n"
    )
    assert discover(folder) is None


def test_case_U10_zero_or_incomplete_execution(folder):
    assert discover(folder, "U02") is None
    (folder / "test_second.py").write_text(
        "import pytest\n@pytest.mark.offline\ndef test_case_U01_second(): assert True\n"
    )
    (folder / "conftest.py").write_text("def pytest_collection_modifyitems(items): items.pop()\n")
    assert discover(folder) is None


def test_case_U10_whole_folder_runs_offline_only(folder):
    (folder / "test_other.py").write_text(
        """import pytest
@pytest.mark.live
def test_case_U02_live(): assert False
@pytest.mark.load
def test_case_U03_load(): assert False
@pytest.mark.offline
def test_case_U04_local(): assert True
"""
    )
    report = discover(folder, None)
    assert report["passed"] == 2
    assert set(report["files"]) == {"test_first.py", "test_other.py"}
