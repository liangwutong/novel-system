import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from novel.bootstrap.config import load_config

pytestmark = pytest.mark.offline
CLI = Path(sys.executable).with_name("novel")
PROBE = "TEST_CREDENTIAL_84F"
TEXT = "账册上的墨迹"


def invoke(folder, *args, **overrides):
    return subprocess.run(
        [CLI, *args],
        cwd=folder,
        timeout=10,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": os.defpath,
            "HOME": str(folder),
            "PYTHONDONTWRITEBYTECODE": "1",
            "NOVEL_API_KEY": PROBE,
            "NOVEL_TEXT": TEXT,
            **overrides,
        },
    )


def test_case_U02_cli_project_anchor(tmp_path):
    expected = load_config(environ={})
    assert expected.workspace == Path(sys.prefix).resolve().parent / "workspace/development"
    first = invoke(tmp_path, "doctor")
    assert first.returncode == 0 and not first.stderr
    report = json.loads(first.stdout)
    assert report["subject"] == expected.subject
    assert report["config_fingerprint"] == expected.fingerprint
    assert not report["outbound"]
    assert TEXT not in first.stdout and PROBE not in first.stdout
    other = tmp_path / "another"
    other.mkdir()
    profile = other / "profile.toml"
    profile.write_text('space="development"', encoding="utf-8")
    second = invoke(other, "--config", profile, "doctor")
    assert second.returncode == 0 and not second.stderr
    again = json.loads(second.stdout)
    assert again["config_fingerprint"] == report["config_fingerprint"]
    assert again["correlation_id"] != report["correlation_id"]
    assert list(other.iterdir()) == [profile]


def test_case_U02_cli_priority(tmp_path):
    base = tmp_path / "base.toml"
    base.write_text('root="workspace"\nbudget_fen=100', encoding="utf-8")
    profile = tmp_path / "profile.toml"
    profile.write_text('space="replay"\nbudget_fen=80', encoding="utf-8")
    args = ["--base-config", base, "--config", profile, "--run-dir", "runs/a", "--budget-fen"]
    ok = invoke(tmp_path, *args, "60", "doctor", NOVEL_BUDGET_FEN="70")
    assert ok.returncode == 0 and not ok.stderr
    expected = load_config(profile, base=base, run_dir=Path("runs/a"), budget_fen=60, environ={})
    assert json.loads(ok.stdout)["config_fingerprint"] == expected.fingerprint
    denied = invoke(tmp_path, *args, "71", "doctor", NOVEL_BUDGET_FEN="70")
    assert denied.returncode == 2 and not denied.stdout
    assert json.loads(denied.stderr)["reason"] == "invalid_limits"


@pytest.mark.parametrize(
    "args",
    [
        [TEXT],
        ["doctor", f"--secret={PROBE}"],
        ["doctor", TEXT],
        ["--budget-fen", PROBE, "doctor"],
        ["--budget-fen", "-1", "doctor"],
        ["--config", "--" + PROBE, "doctor"],
        ["submit", "--target-chars", TEXT],
        ["submit", "--target-chars", PROBE],
        ["submit", "--target-chars", "1_000"],
    ],
)
def test_case_U02_cli_redacts_bad_args(tmp_path, args):
    result = invoke(tmp_path, *args)
    assert result.returncode == 2 and not result.stdout
    assert TEXT not in result.stderr and PROBE not in result.stderr
    assert json.loads(result.stderr)["code"] == "invalid_arguments"


@pytest.mark.parametrize(
    "args",
    [
        ["--config", TEXT, "doctor"],
        ["--run-dir", f"../production/runs/{PROBE}", "doctor"],
        ["status", "--book-id", f"../{TEXT}"],
        ["resume", "--book-id", f"bad/{PROBE}"],
        ["collect", "--book-id", f"bad\\{PROBE}"],
    ],
)
def test_case_U02_cli_bad_paths(tmp_path, args):
    result = invoke(tmp_path, *args)
    assert result.returncode == 2 and not result.stdout
    assert TEXT not in result.stderr and PROBE not in result.stderr
    error = json.loads(result.stderr)
    assert error["code"] == "invalid_config" and len(error["correlation_id"]) == 32


def test_case_U02_cli_foreign_workspace(tmp_path):
    path = tmp_path / "profile.toml"
    for flag, field in [
        ("--base-config", f'root="{tmp_path}/absolute"'),
        ("--base-config", 'root="../escape"'),
        ("--config", 'space="replay"\ncatalog_db="../production/db/catalog.sqlite3"'),
        ("--config", f'space="replay"\nsecret="{PROBE}"\ntext="{TEXT}"'),
    ]:
        path.write_text(field, encoding="utf-8")
        proc = invoke(tmp_path, flag, path, "doctor")
        assert proc.returncode == 2 and not proc.stdout
        assert TEXT not in proc.stderr and PROBE not in proc.stderr
        assert json.loads(proc.stderr)["code"] == "invalid_config"
    assert list(tmp_path.iterdir()) == [path]
