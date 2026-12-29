"""Local amendment of the original non-renewable grant. Neither file contains a key."""

import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from hashlib import sha256

from novel.gateway.budget import Accounting, Ledger, Limits, deepseek_policy
from novel.gateway.budget.window import PROBE, DeepSeekWindow
from novel.gateway.profiles.live import Grant
from novel.prompts.compile.model import canonical
from novel.prompts.routes import FLASH, PRO, archived, current_plan

from .config import _project_root, _read, load_config
from .database import catalog_database
from .flash import _FIELDS, ACCOUNT, ENDPOINT, require
from .flash_session import BudgetNotice
from .runtime import build_runtime

_AMENDMENT = {"previous", "models", "first", "enabled", "budget_fen", "warn_fen"}


def config():
    root = _project_root()
    cfg = load_config(
        root / "config/deepseek.live.toml",
        base=root / ".local/flash/deployment.toml",
        environ={},
    )
    require(
        not archived()
        and cfg.model_plan == current_plan() == "deepseek"
        and cfg.space == "live"
        and cfg.catalog_db == cfg.workspace / "db/catalog.sqlite3"
        and cfg.gateway.outbound
        and len(cfg.gateway.endpoints) == 1
        and cfg.gateway.endpoints[0].base_url == ENDPOINT
        and cfg.gateway.endpoints[0].credential_ref == "novel/live/gateway/deepseek",
        "live_deployment",
    )
    return cfg


def tariff(model):
    # Official calendar covers this grant. Unknown weekdays remain pending.
    holidays = {date(2026, 12, d): False for d in range(15, 32)}
    holidays.update({date(2027, 1, d): d <= 3 for d in range(1, 15)})
    return deepseek_policy(
        model,
        Limits(60, 2000000, 5000, 100000000),
        Limits(10, 500000, 2500, 50000000),
        account=ACCOUNT,
        holidays=holidays,
    )


@dataclass(frozen=True, slots=True)
class Permit:
    config: object
    window: DeepSeekWindow
    proof: str

    @classmethod
    def read(cls, cfg):
        directory = _project_root() / ".local/flash"
        previous = directory / "authorization.toml"
        original = _read(previous, _FIELDS)
        updated = _read(directory / "dual.toml", _AMENDMENT)
        require(
            cfg.space == "live"
            and cfg.gateway.outbound
            and original.keys() == _FIELDS
            and updated.keys() == _AMENDMENT
            and original["enabled"] is updated["enabled"] is True
            and original["uid"] == os.geteuid()
            and original["space"] == cfg.space
            and original["provider"] == "deepseek"
            and original["model"] == FLASH
            and original["endpoint"] == ENDPOINT
            and original["account"] == ACCOUNT
            and original["materials"] == ["synthetic", "generated", "explicitly_licensed"]
            and tuple(sorted(original["purposes"])) == cfg.gateway.purposes
            and updated["previous"] == sha256(previous.read_bytes()).hexdigest()
            and updated["models"] == [FLASH, PRO]
            and updated["first"] == ["W01", "W04"]
            and updated["budget_fen"] == cfg.budget_fen,
            "authorization_mismatch",
        )
        window = DeepSeekWindow(
            original["start"],
            original["end"],
            limit_fen=updated["budget_fen"],
            report_fen=updated["warn_fen"],
        )
        require(window.start <= datetime.now(UTC) < window.end, "authorization_expired")
        proof = sha256(canonical([cfg.fingerprint, updated, window.dates]).encode()).hexdigest()
        return cls(cfg, window, proof)

    def grant(self, profile, policy):
        require(
            profile.scope.config_fingerprint == self.config.fingerprint
            and profile.scope.subject == self.config.subject
            and profile.scope.space == "live"
            and profile.plan == self.config.model_plan == "deepseek"
            and profile.route.provider == "deepseek"
            and profile.endpoint == ENDPOINT
            and profile.account == ACCOUNT
            and profile.purpose in self.config.gateway.purposes
            and policy == tariff(profile.route.model),
            "unauthorized_profile",
        )
        pin = sha256(
            canonical([self.proof, profile.fingerprint, asdict(policy.price)]).encode()
        ).hexdigest()
        return Grant(profile, policy, self.window.limit_fen, self.window.end, pin)

    def active(self, grant):
        current = Permit.read(config())
        return current == self and grant == current.grant(grant.profile, grant.policy)


def _history(ledger, window):
    prior = ledger.db.read(
        lambda c: c.execute(
            "SELECT policy FROM model_attempts WHERE book=? AND state='settled'", (PROBE,)
        ).fetchall()
    )
    require(
        len(prior) == 2 and all(json.loads(r[0]).get("window") == window.dates for r in prior),
        "restore_ledger",
    )
    return ledger.flash_balance(window)


@contextmanager
def metered():
    require(os.environ.get("NOVEL_EXECUTION") == "live", "live_disabled")
    cfg = config()
    permit = Permit.read(cfg)
    require(cfg.catalog_db.is_file(), "restore_ledger")
    runtime = build_runtime(cfg)
    with catalog_database(cfg) as catalog:
        notice = BudgetNotice.current(permit.window)
        ledger = Ledger(catalog, runtime, on_charge=notice)
        _history(ledger, permit.window)
        yield (
            permit,
            Accounting(ledger, tuple(tariff(m) for m in (FLASH, PRO)), flash_window=permit.window),
        )
