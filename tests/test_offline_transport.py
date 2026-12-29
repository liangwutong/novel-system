import os
import sqlite3
import subprocess
import sys

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.transport import transport_for
from ops.tasks.offline import isolation

pytestmark = pytest.mark.offline


def test_case_U10_transport_selection(tmp_path, monkeypatch):
    profile = tmp_path / "profile.toml"
    profile.write_text('space="replay"')
    cfg = load_config(profile, environ={})
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    monkeypatch.setenv("MOONSHOT_API_KEY", "key-marker")

    def forbidden(_):
        pytest.fail("离线不创建真实客户端")

    with pytest.raises(PermissionError, match="missing_replay"):
        transport_for(cfg, live_factory=forbidden)

    def mismatch(_):
        raise LookupError("fixture_mismatch")

    fixed = transport_for(cfg, replay=mismatch, live_factory=forbidden)
    with pytest.raises(LookupError):
        fixed(b"changed")
    for space in ["development", "production", "live"]:
        accounts = {"development": 101, "production": 102, "replay": 103, "live": 104}
        accounts[space] = os.geteuid()
        base = tmp_path / "base.toml"
        base.write_text("[accounts]\n" + "\n".join(f"{k}={v}" for k, v in accounts.items()))
        profile.write_text(f'space="{space}"')
        with pytest.raises(PermissionError, match="live_disabled"):
            transport_for(load_config(profile, base=base), live_factory=forbidden)


def test_case_U10_system_isolation_and_sqlite(tmp_path):
    # A loopback-only negative control. No DNS, external address or actual service.
    cmd, policy = isolation()
    if os.environ.get("NOVEL_EXECUTION") == "offline":
        cmd = []
        assert "NOVEL_PROBE_KEY" not in os.environ
        assert not any(k.lower().endswith(("api_key", "_proxy")) for k in os.environ)
    code = """import socket,sys,errno
with socket.socket() as s:
    result=s.connect_ex(("127.0.0.1",9))
    if sys.platform=="darwin":
        assert result in (errno.EPERM,errno.EACCES),result
    else:
        assert result in (errno.ENETUNREACH,errno.EPERM),result
"""
    subprocess.run([*cmd, sys.executable, "-I", "-c", code], check=True, timeout=6)
    with sqlite3.connect(tmp_path / "test.sqlite3") as db:
        assert db.execute("SELECT 1").fetchone() == (1,)
    db.close()
    assert policy
