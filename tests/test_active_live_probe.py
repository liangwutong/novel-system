"""T10. Two synthetic live-shaped probes, always behind the offline OS barrier."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest

from novel.bootstrap import config, flash, flash_session
from novel.bootstrap.database import catalog_database
from novel.bootstrap.runtime import build_runtime
from novel.gateway.budget import FlashWindow, Ledger, Reservation
from novel.gateway.profiles import live
from novel.gateway.profiles.probes import W04_BLOCKS, writer_probe
from novel.gateway.profiles.registry import Registry
from novel.prompts.routes import FLASH, PRO, flash_replay
from tests.test_config import deployment, toml
from tests.test_flash_budget import usage
from tests.test_flash_wire import METER
from tests.test_provider_response import DONE, event, sse

pytestmark = pytest.mark.offline


def _files(root, start):
    directory = root / ".local/flash"
    directory.mkdir(parents=True)
    deployment(directory, "live")
    purposes = '["probe","writer","review","planning","summary"]'
    previous = toml(
        directory,
        f"""id="synthetic"
start={start.isoformat()}
end={(start + timedelta(days=30)).isoformat()}
uid={os.geteuid()}
space="live"
provider="deepseek"
model="deepseek-flash"
endpoint="https://api.deepseek.com"
account="deepseek-live"
enabled=true
budget_fen=7000
warn_fen=6000
first=["W04","P07"]
materials=["synthetic","generated","explicitly_licensed"]
purposes={purposes}
""",
        "authorization.toml",
    )
    toml(
        directory,
        f"""previous="{sha256(previous.read_bytes()).hexdigest()}"
models=["deepseek-flash","deepseek-v4-pro"]
first=["W01","W04"]
enabled=true
budget_fen=20000
warn_fen=16000
""",
        "dual.toml",
    )
    (root / "config").mkdir()
    toml(
        root / "config",
        f"""model_plan="deepseek"
space="live"
purposes={purposes}
budget_fen=20000
[endpoints]
deepseek="https://api.deepseek.com"
""",
        "deepseek.live.toml",
    )


def _seed(cfg, window, days):
    # Persist both settled charges and a hold left by another book before the switch.
    with catalog_database(cfg) as db, flash_replay():
        ledger = Ledger(db, build_runtime(cfg))
        policy = replace(flash.tariff(), holidays=days)
        old = FlashWindow(window.start, window.end)
        for n, card in enumerate(("W04", "P07"), 1):
            req = Reservation("FlashProbe", card, str(n) * 64, 1, 100, 80, 7000, 0)
            ledger.reserve(policy, req, window=old, probe=(n, card, "probe"))
            assert ledger.settle(req, usage()) == 400400
        extra = Reservation("Prior", "other", "3" * 64, 1, 100, 80, 7000, 0)
        ledger.reserve(policy, extra, window=replace(old, opened=True))
        ledger.unknown(extra)
        return ledger.flash_balance(window)


def _rows(cfg):
    with catalog_database(cfg) as db:
        return db.read(
            lambda c: [
                dict(row)
                for row in c.execute(
                    "SELECT state,held,charged,policy,usage FROM model_attempts "
                    "WHERE book='DeepSeekProbe' ORDER BY started"
                )
            ]
        )


@pytest.mark.parametrize("interrupted", [False, True], ids=["normal", "missing-capability"])
def test_case_T10_active_live_probe_order_meter_and_restart(
    tmp_path, monkeypatch, capsys, interrupted
):
    from novel.bootstrap import deepseek
    from ops.deepseek import run

    root = tmp_path.resolve()
    monkeypatch.chdir(root)
    for module in (config, deepseek, flash, flash_session):
        monkeypatch.setattr(module, "_project_root", lambda: root)
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    _files(root, start)
    # Fixed off-peak calendar keeps this regression independent of local time.
    days = tuple((start.date() + timedelta(days=n), True) for n in range(4))
    tariff = deepseek.tariff
    monkeypatch.setattr(deepseek, "tariff", lambda model: replace(tariff(model), holidays=days))

    reads, posts = [], []

    def credential(profile):
        reads.append(profile.route.model)
        return "synthetic-test-only"

    def handler(request):
        assert (
            request.method == "POST"
            and str(request.url) == "https://api.deepseek.com/chat/completions"
        )
        assert request.headers["authorization"] == "Bearer synthetic-test-only"
        body = json.loads(request.content)
        posts.append(body)
        rows = _rows(cfg)
        assert len(rows) == len(posts)
        assert rows[-1]["state"] == "active" and rows[-1]["held"] > 0
        assert json.loads(rows[-1]["policy"])["model"] == body["model"]
        if len(posts) == 1:
            reply = '{"条目":[{"范围":"件1","决定":"可发送"}]}'
            meter = dict(METER, completion_tokens_details={"reasoning_tokens": 3})
            frame = event(FLASH, reply, "stop", stream=False, usage=meter)
            return httpx.Response(200, json=frame)
        assert len(posts) == 2 and rows[0]["state"] == "settled"
        first = dict(event(PRO, "春雨"), id="resp-2")
        last = dict(event(PRO, "", "stop", usage=METER), id="resp-2")
        return httpx.Response(200, content=sse(first) + sse(last) + DONE)

    monkeypatch.setattr(live, "_credential", credential)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(handler))
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    cfg = deepseek.config()
    assert cfg.workspace == root / "workspace/live"
    window = deepseek.Permit.read(cfg).window
    assert window.start == start and (window.limit_fen, window.report_fen) == (20000, 16000)
    before = _seed(cfg, window, days)
    assert before.settled == 800800 and before.unknown == before.held > 0

    from ops.deepseek import readiness, session
    from ops.tasks import resources

    def ports():
        return [resources._remote(code, resources.deepseek_port) for code in "专快"]

    assert not any(row["ready"] for row in ports())

    with pytest.raises(PermissionError, match="connection_incomplete"):
        readiness()
    with pytest.raises(PermissionError, match="connection_incomplete"), session():
        pytest.fail("missing probes")
    dry = run(send=False)
    assert [r["pending"] for r in dry] == [1, 2]
    assert not reads and not posts and not _rows(cfg)
    if interrupted:

        def stop_before_capability(*args):
            raise RuntimeError("simulated_restart")

        with monkeypatch.context() as partial:
            partial.setattr(Registry, "issue", stop_before_capability)
            with pytest.raises(RuntimeError, match="simulated_restart"):
                run(send=True)
        assert [r["state"] for r in _rows(cfg)] == ["settled"]
        assert not any(row["ready"] for row in ports())
        resumed = run(send=False)
        assert resumed[0]["receipt"] and resumed[1]["pending"] == 2
        assert reads == [FLASH] and len(posts) == 1
    verified = run(send=True)
    assert reads == [FLASH, PRO]
    approval, writing = posts
    assert approval["model"] == FLASH and approval["stream"] is False
    assert approval["thinking"] == {"type": "enabled"} and approval["reasoning_effort"] == "high"
    assert approval["response_format"] == {"type": "json_object"}
    assert writing["model"] == PRO and writing["stream"] is True
    assert writing["thinking"] == {"type": "disabled"} and "reasoning_effort" not in writing
    for body, blocks in ((approval, writer_probe()), (writing, W04_BLOCKS)):
        assert all(text in body["messages"][-1]["content"] for _, text in blocks)
    rows = _rows(cfg)
    assert [r["charged"] for r in rows] == [
        6 * 1000 + 6 * 4000 + 64 * 20,
        6 * 4500 + 6 * 13500 + 64 * 150,
    ]
    assert all(r["state"] == "settled" and r["held"] == 0 for r in rows)
    assert json.loads(rows[0]["usage"])["reasoning_tokens"] == 3

    assert run(send=True) == verified
    with session() as (approved, billing):
        assert billing.flash_window.opened
    assert readiness() == approved.proof
    assert all(row["ready"] for row in ports())
    assert reads == [FLASH, PRO] and len(posts) == 2 and rows == _rows(cfg)
    with deepseek.metered() as (permit, meter):
        balance = meter.ledger.flash_balance(permit.window)
        assert balance.settled == before.settled + sum(r["charged"] for r in rows)
        assert balance.held == before.held and balance.unknown == before.unknown
        assert balance.remaining == before.remaining - balance.probe_cost
    out, err = capsys.readouterr()
    assert "synthetic-test-only" not in out + err
