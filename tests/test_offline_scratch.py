"""U10. Exercise only workspaces created inside this test's private directory."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from ops.tasks import offline

pytestmark = pytest.mark.offline


def test_case_U10_scratch_pytest_reclaims_success_during_the_run(tmp_path):
    example = tmp_path / "test_sample.py"
    example.write_text("""
from pathlib import Path
root = Path(__file__).parent

def test_first(tmp_path):
    (tmp_path / "work.sqlite").write_bytes(b"scratch")
    (root / "passed").write_text(str(tmp_path))

def test_failed(tmp_path):
    assert not Path((root / "passed").read_text()).exists()
    (root / "failed").write_text(str(tmp_path))
    (tmp_path / "explain").write_text("synthetic")
    assert False, "expected diagnostic"
""")
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-c",
            str(offline.ROOT / "pyproject.toml"),
            "-q",
            "--tb=short",
            "-p",
            "no:cacheprovider",
            str(example),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        env=dict(
            PATH=os.defpath,
            HOME=str(tmp_path),
            TMPDIR=str(tmp_path),
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        ),
    )
    assert run.returncode == 1 and "expected diagnostic" in run.stdout
    assert not Path((tmp_path / "passed").read_text()).exists()
    failed = Path((tmp_path / "failed").read_text())
    assert failed.is_relative_to(tmp_path) and (failed / "explain").is_file()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(offline, "ROOT", tmp_path)
    folder = tmp_path / ".local/tmp"
    folder.mkdir(parents=True)
    return folder


def test_case_U10_scratch_parallel_failure_does_not_clean_the_other_run(workspace, monkeypatch):
    paths = []
    ready = Barrier(2, timeout=10)

    def launch(command, *, cwd, env, check):
        root = Path(env["TMPDIR"])
        paths.append(root)
        assert root.parent == workspace and root.name.startswith(f"offline-{os.getpid()}-")
        assert env["HOME"] == str(root) and env["NOVEL_EXECUTION"] == "offline"
        ready.wait()
        assert len(set(paths)) == 2 and not list(offline.leftovers())
        Path(command[-1]).write_text("{}")
        return subprocess.CompletedProcess(command, 1 if command[-2] == "bad" else 0)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(offline.subprocess, "run", launch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        good, bad = (pool.submit(offline._isolated, key) for key in ("good", "bad"))
        with pytest.raises(ValueError):
            bad.result()
        assert good.result()["identity"] == "offline"
    assert not list(workspace.iterdir())


def test_case_U10_scratch_exit_cleanup_and_review_only_after_crash(workspace):
    script = """
import os, signal, sys
from pathlib import Path
from ops.tasks import offline
offline.ROOT=Path(sys.argv[1])
with offline._scratch() as home:
    print(Path(home).name,flush=True)
    if sys.argv[2]=="crash":
        os._exit(20)
    signal.raise_signal(signal.SIGTERM)
"""

    def stop(kind):
        return subprocess.run(
            [sys.executable, "-B", "-c", script, str(offline.ROOT), kind],
            capture_output=True,
            text=True,
            timeout=20,
        )

    exit_status = stop("term")
    assert exit_status.returncode == 143 and not list(workspace.iterdir())
    crash = stop("crash")
    assert crash.returncode == 20
    orphan = crash.stdout.strip()
    (workspace / "unknown").mkdir()
    (workspace / "offline-12345678-invalid").mkdir()
    (workspace / "offline-12345678-abcdefgh").symlink_to(workspace / "unknown")
    before = set(workspace.iterdir())
    assert list(offline.leftovers()) == [orphan]
    assert set(workspace.iterdir()) == before
