"""U02/T05. Synthetic live deployment in an isolated directory. No credential lookup or external transport."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from novel.bootstrap import config, dispatch
from novel.bootstrap.database import book_database, catalog_database
from novel.bootstrap.runtime import build_runtime
from novel.core.rights import Receiver
from novel.gateway.budget import Accounting, DeepSeekWindow, Ledger, Limits, deepseek_policy
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.gateway.profiles import live
from novel.gateway.profiles.registry import Registry
from novel.prompts import RoundKey
from novel.prompts.routes import FLASH, PRO, model_plan
from novel.workflow.lease import LeaseService
from ops.story_gateway import standard_roles
from tests.test_config import deployment, toml

pytestmark = pytest.mark.offline
PLAN = 'model_plan="deepseek"\n'
PROFILE = (
    'space="live"\npurposes=["probe", "writer", "review"]\nbudget_fen=525\n'
    '[endpoints]\ndeepseek="https://api.deepseek.com"\n'
)


@pytest.fixture
def read(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    base = deployment(tmp_path, "live")

    def load(text=PLAN + PROFILE, **options):
        return config.load_config(toml(tmp_path, text), base=base, **options)

    return load


def test_case_U02_live_plan_has_own_configuration_identity(read):
    current = read(environ={})
    old = read(PROFILE, environ={})
    assert current.space == old.space == "live"
    assert current.gateway.outbound and not old.gateway.outbound
    assert current.fingerprint != old.fingerprint
    assert current.catalog_db == old.catalog_db == current.workspace / "db/catalog.sqlite3"
    assert current.gateway.endpoints[0].credential_ref == "novel/live/gateway/deepseek"
    assert not read(environ={}, budget_fen=0).gateway.outbound
    assert read(environ={"NOVEL_BUDGET_FEN": "50"}).budget_fen == 50
    with pytest.raises(config.ConfigError, match="invalid_limits"):
        read(environ={"NOVEL_BUDGET_FEN": "526"})
    for invalid in (
        PLAN + PROFILE + 'kimi="https://api.moonshot.cn/v1"\n',
        PLAN + PROFILE.replace("api.deepseek.com", "example.invalid"),
        PLAN + 'catalog_db="db/new.sqlite3"\n' + PROFILE,
        'model_plan="gemini"\n' + PROFILE,
    ):
        with pytest.raises(config.ConfigError):
            read(invalid, environ={})


def test_case_T05_active_live_scope_requires_meter_and_never_dispatches_offline(read, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline assembly must never check a real permission, read credentials or post")

    monkeypatch.setattr(live, "_credential", forbidden)
    monkeypatch.setattr(live, "_exchange", forbidden)
    cfg = read(environ={})
    runtime = build_runtime(cfg)
    limits = Limits(4, 100000, 8, 200000)
    policies = tuple(
        deepseek_policy(m, limits, limits, account="deepseek-live") for m in (FLASH, PRO)
    )
    who = Receiver("W01", "deepseek", "cn", None, True, True)
    roles = {r.schema.key: r for r in standard_roles(who)}
    with book_database(cfg, "演练") as db, catalog_database(cfg) as cat:
        svc = LeaseService(db, runtime)
        start = datetime.now(UTC) - timedelta(minutes=1)
        window = DeepSeekWindow(
            start, start + timedelta(days=30), limit_fen=cfg.budget_fen, report_fen=410
        )
        meter = Accounting(Ledger(cat, runtime), policies, flash_window=window)
        authority = Authority(forbidden)
        registry = Registry(svc)

        def open_grant(grant):
            return dispatch.live_gateway(
                cfg,
                svc,
                authority,
                registry=registry,
                grant=grant,
                active=forbidden,
                accounting=meter,
            )

        for n, key in enumerate((RoundKey("W01"), RoundKey("W04"))):
            p = roles[key].profile(svc, "deepseek-live", cfg.gateway.endpoints[0])
            g = live.Grant(p, policies[n], cfg.budget_fen, window.end, "a" * 64)
            single = dispatch._live_accounting(cfg, svc, meter, g)
            assert single.policies == (policies[n],) and single.ledger is meter.ledger
            assert single.flash_window is meter.flash_window
            with pytest.raises(DispatchError, match="accounting_scope"):
                dispatch._live_accounting(cfg, svc, meter, replace(g, policy=policies[1 - n]))
            with pytest.raises(DispatchError, match="accounting_scope"):
                dispatch._live_accounting(cfg, svc, replace(meter, flash_window=None), g)
            with pytest.raises(DispatchError, match="accounting_scope"):
                dispatch._live_accounting(
                    cfg, svc, meter, replace(g, expires=window.end + timedelta(days=1))
                )
            with pytest.raises(PermissionError, match="live_disabled"):
                open_grant(g)
            with model_plan("gemini"), pytest.raises(DispatchError, match="wrong_scope"):
                open_grant(g)
