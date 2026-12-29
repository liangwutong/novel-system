"""U10: ordinary runs stay closed; the only exception is a declared local service task."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ops.site import probe_port
from ops.tasks import __main__, offline, resources

pytestmark = pytest.mark.offline


def site(monkeypatch, *answers):
    responses = iter(answers)
    seen = []

    def observe():
        seen.append("服")
        state, version = next(responses)
        return lambda c, n: resources.Snapshot(c, n, state, version)

    monkeypatch.setattr(probe_port, "site_port", observe)
    return seen


def test_case_U10_explicit_site_only(monkeypatch, capsys):
    calls = site(monkeypatch, ("ready", "1" * 64))
    assert __main__.main(["check", "--full"]) == 0
    assert not json.loads(capsys.readouterr().out)["resources"]["服"]["ready"] and not calls
    assert __main__.main(["check", "--site", "--full"]) == 0
    assert json.loads(capsys.readouterr().out)["resources"]["服"]["ready"] and calls == ["服"]


@pytest.mark.parametrize(
    "after",
    [("offline", ""), ("blocked", ""), ("revoked", ""), ("changed", ""), ("ready", "2" * 64)],
)
def test_case_U10_site_record_refuses_lost_or_changed_service(monkeypatch, after):
    calls = site(monkeypatch, ("ready", "1" * 64), after)
    monkeypatch.setattr(offline, "_isolated", lambda *a: {})
    offline.run("U01")
    assert not calls
    with pytest.raises(ValueError, match="服"):
        offline.run("C01", with_site=True)
    assert len(calls) == 2


def test_case_U10_site_os_profile_never_accepts_other_ports(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    for ports in ((9,), (55432,), (55432.0, 53900), (55432, 53900, 9999), (True,)):
        with pytest.raises(ValueError):
            offline.isolation(ports)
    strict, _ = offline.isolation()
    opened, label = offline.isolation((55432, 53900))
    assert "(allow network" not in strict[-1]
    assert "(deny network*)" in opened[-1]
    assert opened[-1].count("(allow network-outbound") == 2
    for n in (55432, 53900):
        assert f'(remote tcp "localhost:{n}")' in opened[-1] and str(n) in label


def test_case_U10_discovery_defers_only_actual_site_tests(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers =\n    offline\n    live\n")
    (tmp_path / "test_sample.py").write_text("""
import pytest
@pytest.mark.offline
def test_case_C01_service():
    assert False
@pytest.mark.live
def test_case_U02_live():
    assert False
@pytest.mark.offline
@pytest.mark.parametrize('n',[1],ids=['case_C01_in_parameter'])
def test_case_U02_regular(n):
    assert n==1
""")
    script = """
from pathlib import Path
import sys, json
from ops.tasks import offline
print(json.dumps(offline.suite(None,Path(sys.argv[1]))))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": os.defpath,
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        },
    )
    report = json.loads(result.stdout.splitlines()[-1])
    assert report["passed"] == 1 and "case_U02_regular" in report["tests"][0]
    assert list(report["deferred"]) == ["C01"]
    assert len(report["deferred"]["C01"]) == 1


def test_case_U10_full_is_separate_and_rejects_lost_discovery(monkeypatch):
    calls = site(monkeypatch, ("ready", "a" * 64), ("ready", "a" * 64))
    run = []
    expected = []

    def launch(command, *, cwd, env, check):
        key = command[-2]
        run.append(key)
        assert env["NOVEL_EXECUTION"] == "offline"
        assert not any(n in env for n in ("KIMI_API_KEY", "AWS_PROFILE", "HTTPS_PROXY"))
        has_ports = "localhost:55432" in " ".join(command)
        assert has_ports == (key == "C01")
        report = {
            "passed": 1,
            "failed": 0,
            "skipped": 0,
            "exit": 0,
            "files": [key + ".py"],
            "tests": ["ordinary" if not key else "database"],
        }
        if not key and expected:
            report["deferred"] = {"C01": list(expected)}
        Path(command[-1]).write_text(json.dumps(report))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(offline.subprocess, "run", launch)
    monkeypatch.setattr(resources, "_local", lambda: {})
    for n in ("KIMI_API_KEY", "AWS_PROFILE", "HTTPS_PROXY"):
        monkeypatch.setenv(n, "not-a-credential")
    assert offline.run()["passed"] == 1 and not calls
    expected.append("database")
    assert offline.run(with_site=True)["passed"] == 2
    assert run == ["", "", "C01"] and calls == ["服", "服"]
    expected.append("omitted")
    with pytest.raises(ValueError):
        site(monkeypatch, ("ready", "a" * 64), ("ready", "a" * 64))
        offline.run(with_site=True)


def test_case_U10_site_offline_unavailable_does_not_open_ports(monkeypatch):
    site(monkeypatch, ("offline", ""))
    monkeypatch.setattr(resources, "_local", lambda: {})
    monkeypatch.setattr(
        offline.subprocess, "run", lambda *a, **k: pytest.fail("unavailable service")
    )
    with pytest.raises(ValueError, match="服"):
        offline.run("C01", with_site=True)


def test_case_U10_site_observer_is_one_shot_and_rejects_malformed(monkeypatch):
    version = "c" * 64
    payload = ["ready", version]
    clock = [1.0]

    def result(cmd, **kw):
        assert cmd[-1] == "ops.site.access"
        assert set(kw["env"]) == {"HOME", "PATH", "TMPDIR", "LIMA_HOME"}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload).encode())

    monkeypatch.setattr(probe_port.subprocess, "run", result)
    monkeypatch.setattr(probe_port.time, "monotonic", lambda: clock[0])
    observed = probe_port.site_port()
    assert observed("服", "current") == resources.Snapshot("服", "current", "ready", version)
    assert observed("服", "again").state == "blocked"
    stale = probe_port.site_port()
    clock[0] += 4
    assert stale("服", "late").state == "blocked"
    payload = {"ready": "fabricated", version: "not a current observation"}
    assert probe_port.site_port()("服", "wrong type").state != "ready"
