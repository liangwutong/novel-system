"""U10. Simulated free space, no live service, downloading, cleanup or disk pressure."""

import json
from types import SimpleNamespace

import pytest

from ops.tasks import __main__, resources

pytestmark = pytest.mark.offline


@pytest.fixture
def volume(tmp_path, monkeypatch):
    disk = SimpleNamespace(total=250 * resources.GB, free=40 * resources.GB)
    monkeypatch.setattr(resources, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(resources.shutil, "disk_usage", lambda path: disk)
    return disk


def test_case_U10_storage_bands_log_notice_and_identity(volume, monkeypatch):
    first = resources.machine_port("机", "test")
    assert first.state == "ready"
    log = resources.ROOT / ".local/deploy/lima/c01/ha.stderr.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"sensitive" * 16)
    assert "lima_notice" not in resources.disk_preflight()
    monkeypatch.setattr(resources, "_LOG_NOTICE", log.stat().st_size)
    for amount, hint in (
        (40, "正常开发"),
        (39, "预计占用"),
        (30, "预计占用"),
        (20, "关注增长"),
        (10, "报告余量"),
        (9, "暂缓"),
    ):
        volume.free = amount * resources.GB
        status = resources.disk_preflight()
        assert status["free_gb"] == amount and hint in status["advice"]
        assert "large_task" not in status
        assert "sensitive" not in str(status) and "停机" in status["lima_notice"]
        assert str(log) not in json.dumps(status)
        assert resources.machine_port("机", "test") == first
    assert log.read_bytes() == b"sensitive" * 16


def test_case_U10_storage_cli_peak_reserve_and_missing_measurement(volume, monkeypatch, capsys):
    monkeypatch.setattr(resources, "probe", lambda *a, **kw: {})

    def run(*args, code=0):
        assert __main__.main(["check", "--full", *args]) == code
        return json.loads(capsys.readouterr().out)["disk"]

    volume.free = 9 * resources.GB
    assert "暂缓" in run()["advice"]
    options = ["--retain-gb", "2.25", "--peak-gb", "4"]
    volume.free = 16_250_000_000
    status = run(*options)["large_task"]
    assert status == dict(
        retain_gb=2.25,
        peak_extra_gb=4,
        reserve_gb=10,
        required_gb=16.25,
        after_peak_gb=10,
        shortfall_gb=0,
        fits=True,
    )
    volume.free -= 1
    short = run(*options, code=3)["large_task"]
    assert not short["fits"] and short["shortfall_gb"] == 1e-9

    def inaccessible(_):
        raise OSError("private-marker")

    monkeypatch.setattr(resources.shutil, "disk_usage", inaccessible)
    report = run(*options, code=3)
    assert report["free_gb"] is report["large_task"]["shortfall_gb"] is None
    assert not report["large_task"]["fits"] and "private-marker" not in str(report)
    assert "未知" in run()["advice"]


def test_case_U10_storage_reject_bad_estimates(volume):
    for value in ("-1", "nan", "0.0000000001", "inf", "1e9"):
        with pytest.raises(SystemExit) as exc:
            __main__.main(["check", "--retain-gb", value, "--peak-gb", "1"])
        assert exc.value.code == 2
    for opts in ((None, 1), (0, 0), (-1, 2), (True, 1)):
        with pytest.raises(ValueError):
            resources.disk_preflight(retain_bytes=opts[0], peak_bytes=opts[1])


def test_case_U10_storage_guest_requires_site_and_both_growth_inputs(volume, monkeypatch, capsys):
    from ops.site import deploy, probe_port

    calls = []

    def read(*args, timeout):
        calls.append(args)
        assert args == ("df", "-k", "--output=avail", "/home")
        return "  Avail\n3974609"

    monkeypatch.setattr(deploy, "guest", read)
    monkeypatch.setattr(probe_port, "site_port", lambda: None)
    monkeypatch.setattr(resources, "probe", lambda *a, **kw: {})
    args = ["check", "--full"]
    opts = ["--guest-retain-gb", "2", "--guest-peak-gb", "1.2"]
    assert __main__.main(args + opts) == 2
    assert __main__.main([*args, "--site", *opts[:2]]) == 2
    assert __main__.main([*args, "--site"]) == 0
    assert not calls and "guest" not in json.loads(capsys.readouterr().out)["disk"]
    assert __main__.main([*args, "--site", *opts]) == 3
    report = json.loads(capsys.readouterr().out)["disk"]
    assert len(calls) == 1
    assert report["guest"]["free_gb"] == 3974609 * 1024 / resources.GB
    assert report["guest"]["required_gb"] == 4.2 and not report["guest"]["fits"]
    assert report["large_task"]["host_fits"] and not report["large_task"]["fits"]


def test_case_U10_storage_guest_and_host_are_checked_independently(volume, monkeypatch):
    from ops.site import deploy

    def run():
        return resources.disk_preflight(
            site=True,
            retain_bytes=resources.GB,
            peak_bytes=0,
            guest_retain_bytes=2 * resources.GB,
            guest_peak_bytes=resources.GB,
        )

    monkeypatch.setattr(deploy, "guest", lambda *a, **kw: "Avail\n3906250")
    volume.free = 14 * resources.GB
    status = run()
    assert status["large_task"]["fits"] and status["guest"]["fits"]
    assert status["guest"]["after_peak_gb"] == 1
    assert status["large_task"]["required_gb"] == 14
    volume.free -= 1
    status = run()
    assert not status["large_task"]["fits"] and status["guest"]["fits"]
    assert status["large_task"]["shortfall_gb"] == 1e-9
    volume.free = 20 * resources.GB

    def unavailable(*a, **kw):
        raise RuntimeError("source-marker")

    for read in (unavailable, lambda *a, **kw: "source-marker\n123\n5000000"):
        monkeypatch.setattr(deploy, "guest", read)
        status = run()
        assert status["guest"]["free_gb"] is status["guest"]["shortfall_gb"] is None
        assert "source-marker" not in str(status) and not status["large_task"]["fits"]
