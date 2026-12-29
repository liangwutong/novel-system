"""Read-only deployment configuration. Credentials are never loaded here."""

import hashlib
import json
import logging
import os
import re
import stat
import sys
import tomllib
import uuid
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ._paths import book_path, checked_path, resource
from ._paths import project_root as _project_root

_SPACES = ("development", "replay", "live", "production")
_SETTINGS = {
    "target_chars",
    "budget_fen",
    "run_dir",
    "catalog_db",
    "purposes",
    "endpoints",
    "model_plan",
}
_GATEWAY = {"probe", "writer", "review", "planning", "summary"}
_LIBRARY = {"local_read", "annotate", "compare"}
_LOG = logging.getLogger(__name__)
_ERRORS = (ValueError, OSError, RecursionError, RuntimeError, TypeError, OverflowError)


class ConfigError(ValueError):
    """Public failures carry stable codes only. Never include parser input."""

    def __init__(self, reason: str, correlation_id: str) -> None:
        self.reason = reason
        self.correlation_id = correlation_id
        super().__init__(reason, correlation_id)


def _event(correlation_id: str, code: str) -> None:
    _LOG.info("config correlation_id=%s code=%s", correlation_id, code)


@dataclass(frozen=True, slots=True)
class Endpoint:
    provider: str
    base_url: str
    credential_ref: str | None


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    subject: str
    replay: bool
    purposes: tuple[str, ...]
    endpoints: tuple[Endpoint, ...]
    outbound: bool = False


@dataclass(frozen=True, slots=True)
class LibraryConfig:
    subject: str
    objects: Path
    database: str
    purposes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    run_dir: Path
    catalog_db: Path
    budget_fen: int
    target_chars: int | None
    correlation_id: str = field(compare=False)
    _identity: tuple[str, int] = field(repr=False)
    _purposes: tuple[str, ...] = field(repr=False)
    _endpoints: tuple[tuple[str, str], ...] = field(repr=False)
    model_plan: str = "deepseek"
    _native_live: bool = field(default=False, repr=False)
    space: str = field(init=False)
    subject: str = field(init=False)
    workspace: Path = field(init=False)
    gateway: GatewayConfig = field(init=False)
    library: LibraryConfig = field(init=False)

    def __post_init__(self):
        """Derive all service identities and paths once, also on dataclasses.replace."""
        _int(self.budget_fen)
        if self.target_chars is not None:
            _int(self.target_chars, 1)
        space, uid = self._identity
        object.__setattr__(self, "space", space)
        subject = f"{self.space}:uid:{uid}"
        real = self.space in ("live", "production")
        if self.model_plan not in ("deepseek", "gemini"):
            raise ValueError("unknown_model_plan")
        # The Cloud adapter currently has no approved account or live transport.
        if real and (
            self.model_plan == "gemini" or any(name == "google" for name, _ in self._endpoints)
        ):
            raise ValueError("google_replay_only")
        project = _project_root()
        root = checked_path(project, project / "workspace")
        workspace = root / self.space
        checked_path(root, workspace / "books")
        run = resource(workspace, "runs", self.run_dir)
        catalog = resource(workspace, "db", self.catalog_db, file=True)
        # An explicit, current live profile declares the deployment intent.
        # The runtime identity, per-role grant and account window are checked independently.
        if self._native_live and (
            space != "live"
            or uid != os.geteuid()
            or self.model_plan != "deepseek"
            or self._endpoints != (("deepseek", "https://api.deepseek.com"),)
            or catalog != workspace / "db/catalog.sqlite3"
        ):
            raise ValueError("invalid_live_profile")
        purposes = tuple(p for p in self._purposes if p in _GATEWAY)
        gateway = GatewayConfig(
            f"{subject}:gateway",
            self.space == "replay",
            purposes,
            tuple(
                Endpoint(name, url, f"novel/{self.space}/gateway/{name}" if real else None)
                for name, url in self._endpoints
            ),
            outbound=self._native_live and bool(purposes) and self.budget_fen > 0,
        )
        library = LibraryConfig(
            f"{subject}:library",
            resource(workspace, "library", "library/objects"),
            f"novel_{self.space}_{uid}",
            tuple(p for p in self._purposes if p in _LIBRARY),
        )
        object.__setattr__(self, "subject", subject)
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "run_dir", run)
        object.__setattr__(self, "catalog_db", catalog)
        object.__setattr__(self, "gateway", gateway)
        object.__setattr__(self, "library", library)

    def activate(self):
        """Scope one book, including its SQLite callbacks. No transport authority is granted."""
        from novel.prompts.routes import model_plan

        return model_plan(self.model_plan)

    @property
    def fingerprint(self) -> str:
        # Keep the original identity for live receipts predating explicit model plans.
        fields = {
            k: v for k, v in asdict(self).items() if k != "correlation_id" and not k.startswith("_")
        }
        if self.space in ("live", "production") and not self._native_live:
            fields.pop("model_plan")
        payload = json.dumps(
            {"schema": 1, **fields},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def startup_report(self) -> dict[str, str | bool]:
        return {
            "space": self.space,
            "subject": self.subject,
            "outbound": self.gateway.outbound,
            "correlation_id": self.correlation_id,
            "config_fingerprint": self.fingerprint,
        }

    def book_dir(self, book_id: str) -> Path:
        try:
            return book_path(self.workspace, book_id)
        except _ERRORS:
            pass
        _event(self.correlation_id, "invalid_book_path")
        raise ConfigError("invalid_book_path", self.correlation_id)


def _source_signature(st: os.stat_result) -> tuple[int, ...]:
    if (
        not stat.S_ISREG(st.st_mode)
        or st.st_nlink != 1
        or st.st_uid != os.geteuid()
        or st.st_mode & 0o022
    ):
        raise ValueError("unsafe_source")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _read(path: Path, allowed: set[str]) -> dict:
    # Read through the exact inode inspected. Follow no untrusted symlink, even
    # in parent components. Directory descriptors pin the lookup during reads.
    absolute = path.absolute()
    if sys.platform == "darwin" and absolute.parts[1:2] in (("tmp",), ("var",)):
        absolute = Path("/private").joinpath(*absolute.parts[1:])
    with ExitStack() as stack:
        directory = None
        for component in absolute.parts[:-1]:
            directory = os.open(
                component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            stack.callback(os.close, directory)
        name = absolute.name
        requested = _source_signature(os.stat(name, dir_fd=directory, follow_symlinks=False))
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(name, flags, dir_fd=directory)
        stack.callback(os.close, fd)
        if _source_signature(os.fstat(fd)) != requested:
            raise ValueError("source_changed")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            values = tomllib.load(stream)
        if (
            _source_signature(os.fstat(fd)) != requested
            or _source_signature(os.stat(name, dir_fd=directory, follow_symlinks=False))
            != requested
        ):
            raise ValueError("source_changed")
    if not values.keys() <= allowed:
        raise ValueError("unknown_key")
    return values


def _int(value: object, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("invalid_integer")
    return value


def _number(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch("[0-9]+", value):
        raise ValueError("invalid_environment")
    return int(value)


def _identity(space: str, base: dict) -> tuple[str, int]:
    uid = os.geteuid()
    if "accounts" in base:
        accounts = base["accounts"]
        if not isinstance(accounts, dict) or set(accounts) != set(_SPACES):
            raise ValueError("accounts")
        enabled = {name: _int(x) for name, x in accounts.items() if x is not False}
        if len(set(enabled.values())) != len(enabled) or enabled.get(space) != uid:
            raise ValueError("account_mismatch")
    elif space in ("live", "production"):
        raise ValueError("missing_accounts")
    return space, uid


def _service_settings(settings: dict):
    purposes = settings.get("purposes", [])
    if not isinstance(purposes, list) or len(set(purposes)) != len(purposes):
        raise ValueError("purposes")
    if not set(purposes) <= _LIBRARY | _GATEWAY:
        raise ValueError("purpose")

    allowed = {"kimi": "https://api.moonshot.cn/v1", "deepseek": "https://api.deepseek.com"}
    if "qwen_host" in settings:
        host = settings["qwen_host"]
        if not re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)?dashscope\.aliyuncs\.com", host):
            raise ValueError("host")
        allowed["qwen"] = f"https://{host}/compatible-mode/v1"
    endpoints = settings.get("endpoints", {})
    if isinstance(endpoints, dict) and "google" in endpoints:
        from novel.gateway.providers.gemini import valid_endpoint

        if not valid_endpoint(endpoints["google"]):
            raise ValueError("endpoint")
        allowed["google"] = endpoints["google"]
    if not isinstance(endpoints, dict) or not endpoints.items() <= allowed.items():
        raise ValueError("endpoint")
    return tuple(sorted(purposes)), tuple(sorted(endpoints.items()))


def load_config(
    path: Path | None = None,
    *,
    base: Path | None = None,
    environ: Mapping[str, str] | None = None,
    run_dir: Path | None = None,
    budget_fen: int | None = None,
    target_chars: int | None = None,
    book_id: str | None = None,
) -> RuntimeConfig:
    """Resolve trusted base, explicit profile, allowlisted environment, then CLI."""
    correlation = uuid.uuid4().hex
    reason = "invalid_source"
    try:
        if any(p is not None and not isinstance(p, Path) for p in (base, path)):
            raise ValueError("source_path")
        defaults = _read(base, _SETTINGS | {"root", "accounts", "qwen_host"}) if base else {}
        profile = _read(path, _SETTINGS | {"space"}) if path else {"space": "development"}
        space = profile.get("space")
        if space not in _SPACES:
            raise ValueError("space")
        reason = "invalid_identity"
        identity = _identity(space, defaults)
        reason = "invalid_limits"
        values = defaults | profile
        native_live = space == "live" and "model_plan" in profile
        env = os.environ if environ is None else environ
        for layer in (defaults, profile):
            if "budget_fen" in layer:
                _int(layer["budget_fen"])
            if "target_chars" in layer:
                _int(layer["target_chars"], 1)
        for name in ("target_chars", "budget_fen"):
            key = "NOVEL_" + name.upper()
            if key in env:
                values[name] = _int(_number(env[key]), minimum=int(name == "target_chars"))
        ceiling = values.get("budget_fen", 0)
        if native_live and ceiling > profile.get("budget_fen", 0):
            raise ValueError("budget_increase")
        if budget_fen is None:
            budget_fen = ceiling
        elif _int(budget_fen) > ceiling:
            raise ValueError("budget_increase")
        if target_chars is None:
            target_chars = values.get("target_chars")
        else:
            _int(target_chars, 1)

        reason = "invalid_services"
        purposes, endpoints = _service_settings(values)
        reason = "invalid_workspace"
        if values.get("root", "workspace") != "workspace":
            raise ValueError("fixed_root")
        run = env.get("NOVEL_RUN_DIR", values.get("run_dir", "runs"))
        cfg = RuntimeConfig(
            _identity=identity,
            run_dir=run if run_dir is None else run_dir,
            catalog_db=values.get("catalog_db", "db/catalog.sqlite3"),
            budget_fen=budget_fen,
            target_chars=target_chars,
            correlation_id=correlation,
            _purposes=purposes,
            _endpoints=endpoints,
            model_plan=values.get("model_plan", "deepseek"),
            _native_live=native_live,
        )
        if book_id is not None:
            book_path(cfg.workspace, book_id)
        _event(correlation, "ready")
        return cfg
    except _ERRORS:
        pass
    # Raise outside the handler so even a captured exception's __context__ can't
    # expose the original TOML, filesystem path or environment value.
    _event(correlation, reason)
    raise ConfigError(reason, correlation)
