"""U10 资源就绪只报告现场能力，不签发验收或外发权限。"""

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from ops.tasks import resources as r
from ops.tasks.resources import RESOURCES

pytestmark = pytest.mark.offline


def test_case_U10_resources_read_only_default(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("资源核对不得写盘或外发")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(Path, "write_text", forbidden)
    monkeypatch.setattr(Path, "write_bytes", forbidden)
    monkeypatch.setenv("NOVEL_ALLOW_SEND", "true")
    monkeypatch.setenv("GOOGLE_API_KEY", "probe-only-marker")
    rows = r.probe()
    assert set(rows) == RESOURCES
    for code, row in rows.items():
        assert type(row["ready"]) is bool and type(row["invalidated"]) is bool
        assert isinstance(row["version"], str) and row["reason"]
        if code not in "基库":
            assert not row["ready"] and not row["invalidated"] and row["recover"]
    assert "probe-only-marker" not in json.dumps(rows)
    assert r._sqlite_version() == sqlite3.sqlite_version


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(r, "_tools", lambda: "0.13.15")
    monkeypatch.setattr(r, "_sqlite_version", lambda: "3.55.0")
    monkeypatch.setattr(r, "_writable", lambda: True)


def test_case_U10_resources_empty_history_and_local_failures(local, monkeypatch):
    rows = r.probe()
    assert rows["基"]["ready"] and rows["库"]["ready"]
    monkeypatch.setattr(r, "_sqlite_version", lambda: "3.51.2")
    rows = r.probe()
    assert rows["基"]["ready"] and not rows["库"]["ready"]
    monkeypatch.setattr(r, "_sqlite_version", lambda: "3.55.0")
    monkeypatch.setattr(r, "_writable", lambda: False)
    rows = r.probe()
    assert all(not rows[code]["ready"] and not rows[code]["invalidated"] for code in "基库")


def test_case_U10_resources_scope_freshness_and_redaction(local):
    digest = "a" * 64
    captured = []

    def ready(code, nonce):
        captured.append(r.Snapshot(code, nonce, "ready", digest))
        return captured[-1]

    def broken(code, nonce):
        raise OSError("probe-only-marker")

    ports = {
        "专": ready,
        "快": broken,
        "机": lambda c, n: r.Snapshot("专", n, "ready", digest),
        "向": lambda c, n: r.Snapshot(c, n, "ready", "probe-only-marker"),
        "双": lambda c, n: {"ready": True},
    }
    rows = r.probe(ports=ports)
    assert {code for code, row in rows.items() if row["ready"]} == set("基库专")
    assert rows["专"]["version"] == digest
    assert "probe-only-marker" not in json.dumps(rows)
    again = r.probe(ports={"专": lambda c, n: captured[0]})
    assert not again["专"]["ready"]


@pytest.mark.parametrize(
    ("state", "invalidated"),
    [("offline", False), ("blocked", False), ("revoked", True), ("changed", True)],
)
def test_case_U10_resources_port_outcomes(local, state, invalidated):
    rows = r.probe(ports={"摘": lambda c, n: r.Snapshot(c, n, state)})
    assert not rows["摘"]["ready"]
    assert rows["摘"]["invalidated"] is invalidated
    assert rows["摘"]["recover"]
    assert not rows["双"]["invalidated"]


def test_case_U10_resources_tool_drift_and_fts_failure(local, monkeypatch):
    monkeypatch.setattr(r, "_tools", lambda: "0.13.14")
    rows = r.probe()
    assert rows["基"]["invalidated"] and not rows["基"]["ready"]
    assert rows["库"]["ready"]

    def unavailable():
        raise OSError("sensitive-failure")

    monkeypatch.setattr(r, "_tools", unavailable)
    monkeypatch.setattr(r, "_sqlite_version", unavailable)
    rows = r.probe()
    assert all(not rows[code]["ready"] and not rows[code]["invalidated"] for code in "基库")
    assert "sensitive-failure" not in json.dumps(rows)


def test_case_U10_resources_unsupported_and_local_override():
    for key in ("基", "库", "未知"):
        with pytest.raises(ValueError):
            r.probe(ports={key: lambda c, n: r.Snapshot(c, n, "ready", "f" * 64)})


def test_case_U10_resources_do_not_read_history(local, monkeypatch):
    # The probe describes the machine; only the evidence checker reads execution history.
    read = r._read

    def local_only(path):
        assert not path.startswith("docs/")
        return read(path)

    monkeypatch.setattr(r, "_read", local_only)
    assert r.probe()["基"]["ready"]


def test_case_U10_machine_checks_space_without_tracking_each_write(local, monkeypatch):
    from types import SimpleNamespace

    disk = SimpleNamespace(total=1000, free=20)
    monkeypatch.setattr(r.shutil, "disk_usage", lambda _: disk)
    ports = {"机": r.machine_port}
    row = r.probe(ports=ports)["机"]
    assert row["ready"] and len(row["version"]) == 64
    disk.free -= 1
    assert row == r.probe(ports=ports)["机"]
    disk.free = 0
    assert not r.probe(ports=ports)["机"]["ready"]
    disk.free = 20
    monkeypatch.setattr(r, "_writable", lambda: False)
    assert not r.probe(ports=ports)["机"]["ready"]


def test_case_U10_flash_explicit_identity_receipts_balance_and_revocation(
    local, monkeypatch, tmp_path
):
    from contextlib import contextmanager
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from novel.bootstrap import flash, flash_session
    from novel.gateway.budget import PROBE, Ledger
    from ops import flash_receipts

    cfg = SimpleNamespace(
        space="live",
        subject="live:test",
        fingerprint="a" * 64,
        budget_fen=7000,
        gateway=SimpleNamespace(replay=False, purposes=("probe",)),
        catalog_db=tmp_path / "catalog.sqlite3",
        book_dir=lambda name: tmp_path / name,
    )
    start = datetime.now(UTC) - timedelta(hours=1)
    terms = dict(
        id="internal-example",
        start=start,
        end=start + timedelta(days=30),
        uid=r.os.geteuid(),
        space="live",
        provider="deepseek",
        model="deepseek-flash",
        endpoint=flash.ENDPOINT,
        account=flash.ACCOUNT,
        enabled=True,
        budget_fen=7000,
        warn_fen=6000,
        first=["W04", "P07"],
        materials=["synthetic", "generated", "explicitly_licensed"],
        purposes=["probe"],
    )
    seen = []
    flags = SimpleNamespace(remaining=100, busy=False, complete=True, rotate=False)

    @contextmanager
    def reader(path, subject, book=""):
        assert path.is_relative_to(tmp_path) and subject == cfg.subject
        if flags.busy:
            raise PermissionError("database_busy")
        seen.append(book)
        yield SimpleNamespace(
            identity=SimpleNamespace(
                subject=subject, book_id=book, kind="book" if book else "catalog"
            )
        )

    def connection(ledger, permit, service):
        assert service.book == PROBE
        if not flags.complete:
            raise PermissionError("connection_incomplete")
        if flags.rotate:
            terms["id"] = "replacement"
        return permit.window

    monkeypatch.setattr(flash, "_project_root", lambda: tmp_path)
    monkeypatch.setattr(flash, "config", lambda: cfg)
    monkeypatch.setattr(flash, "_read", lambda path, fields: seen.append("terms") or terms.copy())
    monkeypatch.setattr(flash_receipts, "readonly", reader)
    monkeypatch.setattr(flash_session, "initial", connection)
    monkeypatch.setattr(Ledger, "flash_balance", lambda self, window: flags)
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("禁止外发"))

    from ops.tasks import historical

    monkeypatch.setitem(r._RECOVERY, "深", "历史账本")

    def row():
        return r._remote("深", historical.flash_port)

    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    assert not row()["ready"] and not seen
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    ready = row()
    assert ready["ready"] and PROBE in seen and "" in seen
    assert ready["version"] == flash.Permit.read(cfg).proof
    flags.remaining = 1
    assert row() == ready
    flags.remaining = 0
    assert not row()["ready"] and not row()["invalidated"]
    flags.remaining = 100
    flags.complete = False
    assert not row()["ready"] and not row()["invalidated"]
    flags.complete, flags.busy = True, True
    busy = row()
    assert not busy["ready"] and not busy["invalidated"]
    flags.busy, flags.rotate = False, True
    assert row()["invalidated"]
    flags.rotate = False
    terms["enabled"] = False
    revoked = row()
    assert not revoked["ready"] and revoked["invalidated"]
    terms["account"] = "unrelated"
    assert not row()["invalidated"]
    terms["account"] = flash.ACCOUNT
    terms["enabled"] = True
    terms["start"] -= timedelta(days=31)
    terms["end"] -= timedelta(days=31)
    assert not row()["ready"] and not row()["invalidated"]
