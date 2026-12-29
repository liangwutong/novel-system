import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline
CLI = Path(sys.executable).with_name("novel")


def invoke(folder, *args, command=None):
    env = {"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(folder)}
    return subprocess.run(
        [*(command or [CLI]), *args],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        check=False,
    )


def test_case_U01_help(tmp_path):
    proc = invoke(tmp_path, "--help")
    assert proc.returncode == 0
    for name in ("doctor", "submit", "status", "resume", "collect"):
        assert name in proc.stdout
    assert list(tmp_path.iterdir()) == []


def test_case_U01_doctor(tmp_path):
    proc = invoke(tmp_path, "doctor")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["status"] == "ok"
    assert data["space"] == "development"
    assert data["python"] == "3.12.16" and data["sqlite"]
    assert data["database"] == "sqlite"
    assert data["roles"] == [] and data["outbound"] is False
    assert data["version"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "args",
    [
        [
            "submit",
            "--request-id",
            "请求-1",
            "--outline",
            "提纲.txt",
            "--attachments",
            "list.json",
            "--output",
            "out",
            "--target-chars",
            "150000",
        ],
        *[[name, "--book-id", "书-1"] for name in ["status", "resume", "collect"]],
    ],
)
def test_case_U01_missing_input_or_unowned_book(tmp_path, args):
    proc = invoke(tmp_path, *args)
    error = json.loads(proc.stderr)
    if args[0] == "submit":
        assert proc.returncode == 2 and "提纲.txt" not in proc.stderr
    else:
        assert proc.returncode == 4 and error["code"] == "not_found"
    assert not proc.stdout and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "payload",
    [
        'space = "production"',
        'secret = "SENSITIVE"',
        "space=3",
        "[bad",
        "space=[]",
        "",
    ],
)
def test_case_U01_invalid_config(tmp_path, payload):
    path = tmp_path / "配置.toml"
    path.write_text(payload, encoding="utf-8")
    proc = invoke(tmp_path, "--config", path, "doctor")
    assert proc.returncode == 2
    assert json.loads(proc.stderr)["code"] == "invalid_config"
    assert "SENSITIVE" not in proc.stderr
    assert not proc.stdout and list(tmp_path.iterdir()) == [path]


def test_case_U01_local_config(tmp_path):
    path = tmp_path / "配置.toml"
    path.write_text('space = "replay"', encoding="utf-8")
    proc = invoke(tmp_path, "--config", path, "doctor")
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["space"] == "replay"


def test_case_U01_missing_sqlite(tmp_path):
    code = """import sys
sys.modules['_sqlite3'] = None
from novel.bootstrap.cli import main
sys.exit(main())
"""
    proc = invoke(tmp_path, "doctor", command=[sys.executable, "-I", "-c", code])
    assert proc.returncode == 3
    assert json.loads(proc.stderr)["code"] == "missing_dependency"
    assert not proc.stdout and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "args",
    [
        ["status"],
        ["collect"],
        ["resume"],
        ["submit"],
        [
            "submit",
            "--request-id",
            "a",
            "--outline",
            "a",
            "--attachments",
            "b",
            "--output",
            "c",
            "--target-chars",
            "0",
        ],
    ],
)
def test_case_U01_required_args(tmp_path, args):
    proc = invoke(tmp_path, *args)
    assert proc.returncode == 2 and not proc.stdout
    assert not list(tmp_path.iterdir())
