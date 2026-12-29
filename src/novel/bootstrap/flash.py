"""Live deployment gate. An operator file is checked again before each physical send."""

import os
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from hashlib import sha256

from novel.gateway.budget import FlashWindow, Limits, flash_policy
from novel.gateway.profiles.live import Grant
from novel.prompts.compile.model import canonical
from novel.prompts.routes import FLASH

from .config import _project_root, _read, load_config

ENDPOINT = "https://api.deepseek.com"
ACCOUNT = "deepseek-live"
_FIELDS = set(
    "id start end uid space provider model endpoint account enabled budget_fen warn_fen first materials purposes".split()
)


def require(condition, code="live_permission"):
    if not condition:
        raise PermissionError(code)


def config():
    root = _project_root()
    cfg = load_config(
        root / "config/flash.toml", base=root / ".local/flash/deployment.toml", environ={}
    )
    require(
        cfg.space == "live"
        and cfg.catalog_db == cfg.workspace / "db/catalog.sqlite3"
        and cfg.budget_fen == 7000
        and len(cfg.gateway.endpoints) == 1
        and cfg.gateway.endpoints[0].base_url == ENDPOINT
    )
    return cfg


def _terms(cfg):
    raw = _read(_project_root() / ".local/flash/authorization.toml", _FIELDS)
    require(
        raw.keys() == _FIELDS
        and raw["enabled"] is True
        and raw["space"] == cfg.space == "live"
        and raw["uid"] == os.geteuid()
        and raw["account"] == ACCOUNT
        and raw["model"] == FLASH
        and raw["provider"] == "deepseek"
        and raw["endpoint"] == ENDPOINT
        and raw["first"] == ["W04", "P07"]
        and raw["materials"] == ["synthetic", "generated", "explicitly_licensed"]
        and raw["budget_fen"] == cfg.budget_fen == 7000
        and raw["warn_fen"] == 6000
        and tuple(sorted(raw["purposes"])) == cfg.gateway.purposes
    )
    window = FlashWindow(raw.pop("start"), raw.pop("end"))
    require(window.start <= datetime.now(UTC) < window.end, "authorization_expired")
    return window, sha256(canonical([cfg.fingerprint, raw, window.dates]).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Permit:
    config: object
    window: FlashWindow
    proof: str

    @classmethod
    def read(cls, cfg):
        return cls(cfg, *_terms(cfg))

    def grant(self, profile, policy):
        require(
            profile.scope.config_fingerprint == self.config.fingerprint
            and profile.route.model == FLASH
            and profile.endpoint == ENDPOINT
            and profile.account == policy.account == ACCOUNT
            and profile.route.provider == "deepseek"
            and profile.purpose in self.config.gateway.purposes
        )
        pin = sha256(
            canonical([self.proof, profile.fingerprint, asdict(policy.price)]).encode()
        ).hexdigest()
        return Grant(profile, policy, self.config.budget_fen, self.window.end, pin)

    def active(self, grant):
        current = Permit.read(config())
        return current == self and grant == current.grant(grant.profile, tariff())


def tariff():
    # Verified December weekdays. Do not infer the 2027 holiday calendar.
    ordinary = {date(2026, 12, d): False for d in range(15, 32)}
    ceiling = Limits(60, 2000000, 5000, 100000000)
    return flash_policy(ceiling, Limits(10, 500000, 2500, 50000000), holidays=ordinary)
