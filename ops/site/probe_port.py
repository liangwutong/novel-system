"""Collect once outside U10; consume once inside. No key or service access in the port."""

import json
import subprocess
import time

from ops.tasks.resources import Port, Snapshot

from . import BASE, ENV, ROOT


def site_port() -> Port:
    """Immediately before probe(), get one new answer from the private observer."""
    state, version = "offline", ""
    try:
        proc = subprocess.run(
            [BASE / "venv/bin/python", "-E", "-s", "-B", "-m", "ops.site.access"],
            cwd=ROOT,
            env=ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
            check=True,
        )
        data = json.loads(proc.stdout)
        if isinstance(data, list) and len(data) == 2 and all(isinstance(v, str) for v in data):
            state, version = data
    except (ValueError, subprocess.SubprocessError, OSError):
        pass
    ends = time.monotonic() + 3

    def consume(code, nonce):
        nonlocal ends
        if code != "服" or time.monotonic() >= ends:
            return Snapshot(code, nonce, "blocked")
        ends = 0
        return Snapshot(code, nonce, state, version)

    return consume
