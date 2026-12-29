"""Read-only readiness checks. A positive result cannot authorize a request."""

import os
import re
import secrets
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RECOVERY = {
    "基": "核对 Git、目录写权限、项目 uv 和 Python。",
    "库": "核对 SQLite ≥3.51.3、FTS5 和本地可写空间。",
    "服": "检查隔离库、扩展、对象服务及凭据。",
    "向": "检查本机 BGE-M3 权重、分词及向量实算。",
    "排": "检查本机 BGE-Reranker-v2-m3 权重及重排实算。",
    "专": "核对 DeepSeek Pro 身份、接入检查记录、许可及余额。",
    "快": "核对 DeepSeek Flash 身份、接入检查记录、许可及余额。",
    "摘": "核对原段的连续区间、发送和留存许可。",
    "双": "核对不同来源的作品及相应用途许可。",
    "机": "检查当前设备与可用容量。",
}
RESOURCES = frozenset(_RECOVERY)
_STATES = {
    "ready": "现场前提已核，执行时仍须逐项确认",
    "offline": "端口暂时不可用",
    "blocked": "当前使用条件未满足",
    "local": "本地原件及基础用途已核，索引或模型使用条件未齐",
    "revoked": "现场确认权限已撤回",
    "changed": "现场确认依赖版本已变化",
}


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Trusted adapter reply bound to this resource and one probe only."""

    code: str
    nonce: str
    state: str
    version: str = ""


Port = Callable[[str, str], Snapshot]


def _row(code, state, reason="", version=""):
    return {
        "ready": state == "ready",
        "invalidated": state in ("revoked", "changed"),
        "reason": reason or _STATES[state],
        "recover": "" if state == "ready" else _RECOVERY[code],
        "version": version,
    }


def _remote(code: str, port: Port | None):
    if port is None:
        return _row(code, "blocked", "未接入该项的现场核验端口")
    nonce = secrets.token_hex(16)
    try:
        reply = port(code, nonce)
    except Exception:
        # External exceptions can include private paths, tokens and customer content.
        return _row(code, "offline")
    if (
        type(reply) is not Snapshot
        or any(type(v) is not str for v in (reply.code, reply.nonce, reply.state, reply.version))
        or reply.code != code
        or reply.nonce != nonce
        or reply.state not in _STATES
    ):
        return _row(code, "blocked", "现场答复无效或不属于本次检查")
    digest = reply.version if re.fullmatch("[0-9a-f]{64}", reply.version) else ""
    if reply.state == "ready" and not digest:
        return _row(code, "blocked", "现场答复缺版本摘要")
    return _row(code, reply.state, version=digest)


def _read(relative):
    path = ROOT / relative
    if not path.is_relative_to(ROOT) or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("非项目原文件")
    return path.read_bytes()


def _writable():
    # Never open the database, write a test file or traverse an aliased workspace.
    for directory in (ROOT, ROOT / "workspace", ROOT / "workspace/development"):
        if directory.is_symlink():
            return False
        if not directory.exists():
            break
        if not directory.is_dir() or not os.access(directory, os.W_OK | os.X_OK):
            return False
        if not shutil.disk_usage(directory).free:
            return False
    return True


def _tools():
    uv = ROOT / ".local/bin/uv"
    git = shutil.which("git", path=os.defpath)
    if (
        not git
        or not uv.is_file()
        or uv.resolve() != uv
        or not os.access(uv, os.X_OK)
        or not _read("uv.lock")
    ):
        raise ValueError("工具不齐")
    # Run version commands only, with no project secrets or user configuration.
    for executable, pattern in (
        (git, rb"git version \d+\.\d+"),
        (uv, rb"uv (\d+\.\d+\.\d+)\b"),
    ):
        result = subprocess.run(
            [executable, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            cwd=ROOT,
            timeout=4,
            check=True,
            env={"PATH": os.defpath, "UV_OFFLINE": "1", "UV_NO_CONFIG": "1"},
        )
        match = re.match(pattern, result.stdout)
        if not match:
            raise ValueError("工具版本")
    return match[1].decode("ascii")


def _sqlite_version():
    import sqlite3

    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("CREATE VIRTUAL TABLE sample USING fts5(body)")
            db.execute("INSERT INTO sample VALUES ('初章')")
            if db.execute("SELECT body FROM sample WHERE sample MATCH '初章'").fetchall() != [
                ("初章",)
            ]:
                raise ValueError("FTS5")
            return db.execute("SELECT sqlite_version()").fetchone()[0]
    except sqlite3.Error as exc:
        raise ValueError("SQLite/FTS5") from exc


def _local():
    try:
        if not _writable():
            return {c: _row(c, "blocked", "本地目录不可写或无可用空间") for c in "基库"}
        if (
            sys.implementation.name != "cpython"
            or Path(sys.prefix).resolve() != ROOT / ".venv"
            or not Path(sys.executable).resolve().is_relative_to(ROOT / ".local/python")
        ):
            return {c: _row(c, "blocked", "未使用项目独立解释器") for c in "基库"}
        python = _read(".python-version").decode().strip()
        spec = tomllib.loads(_read("pyproject.toml").decode())
        uv = spec["tool"]["uv"]["required-version"]
        actual = ".".join(map(str, sys.version_info[:3]))
        if actual != python or spec["project"]["requires-python"] != f"=={actual}":
            return {c: _row(c, "changed", "CPython 与锁定或实测版本不符") for c in "基库"}
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        return {c: _row(c, "blocked", "项目解释器或锁定配置不可核验") for c in "基库"}

    try:
        installed = _tools()
        version = f"CPython {actual} / uv {installed}"
        if uv != f"=={installed}":
            base = _row("基", "changed", "uv 与锁定或实测版本不符", version)
        else:
            base = _row("基", "ready", "项目工具链与目录可用，空目录复建另验", version)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        base = _row("基", "blocked", "Git、项目 uv 或锁文件不可核验")

    try:
        installed = _sqlite_version()
        if tuple(map(int, installed.split("."))) < (3, 51, 3):
            db = _row("库", "blocked", "已加载 SQLite 低于 3.51.3", installed)
        else:
            db = _row("库", "ready", "内存 FTS5 查回中文，写盘、WAL 与恢复需另行验证", installed)
    except (ImportError, ValueError, OSError):
        db = _row("库", "blocked", "SQLite 或内存 FTS5 中文检索失败")
    return {"基": base, "库": db}


def encoder_port(code, nonce):
    from ops import encoder

    return Snapshot("向", nonce, "ready", encoder.probe())


def probe(*, ports: Mapping[str, Port] | None = None) -> dict[str, dict]:
    """Report direct prerequisites, never inferred permissions or completed tasks."""
    ports = {} if ports is None else ports
    if set(ports) - (RESOURCES - set("基库")):
        raise ValueError("现场端口编号无效或试图覆盖本地检查")
    rows = _local()
    for code in _RECOVERY:
        if code not in rows:
            rows[code] = _remote(code, ports.get(code))
    return rows


def rank_port(code, nonce):
    from ops.encoder import Reranker

    if not _writable():
        return Snapshot("排", nonce, "blocked")
    with Reranker() as reranker:
        return Snapshot("排", nonce, "ready", reranker.version)


# Instant observations are separate from task evidence and resource versions.
GB = 1_000_000_000
_DISK_RESERVE = 10 * GB
_LOG_NOTICE = 256 << 20


def _guest_free():
    """C01 rootless volumes use the guest filesystem that contains /home."""
    try:
        from ops.site.deploy import guest

        rows = guest("df", "-k", "--output=avail", "/home", timeout=6).splitlines()
        if len(rows) == 2 and re.fullmatch(r"[0-9]+", rows[1].strip()):
            return int(rows[1]) * 1024
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def _room(free, retain, peak, reserve):
    growth = retain + peak
    needed = growth + reserve
    return dict(
        retain_gb=retain / GB,
        peak_extra_gb=peak / GB,
        reserve_gb=reserve / GB,
        required_gb=needed / GB,
        after_peak_gb=(free - growth) / GB if free is not None else None,
        shortfall_gb=max(0, needed - free) / GB if free is not None else None,
        fits=free is not None and free >= needed,
    )


def disk_preflight(
    *,
    retain_bytes=None,
    peak_bytes=None,
    site=False,
    guest_retain_bytes=None,
    guest_peak_bytes=None,
):
    """Budget one large operation on the project volume. No allocation or deletion."""
    try:
        free = shutil.disk_usage(ROOT).free
    except OSError:
        free = None
    if free is None:
        advice = "可用空间未知，执行大型任务前先核实"
    elif free >= 40 * GB:
        advice = "正常开发"
    elif free >= 30 * GB:
        advice = "正常开发，核对大型任务的预计占用"
    elif free >= 20 * GB:
        advice = "关注增长，清理已确认无用的临时文件"
    elif free >= _DISK_RESERVE:
        advice = "报告余量，核实大型任务及临时空间需求"
    else:
        advice = "暂缓明显增量写入，优先保护已有数据"
    report = dict(free_gb=free / GB if free is not None else None, advice=advice)
    log = ROOT / ".local/deploy/lima/c01/ha.stderr.log"
    try:
        if log.resolve(strict=True) == log and log.is_file():
            size = log.stat().st_size
            report["lima_log_mib"] = round(size / (1 << 20), 2)
            if size >= _LOG_NOTICE:
                report["lima_notice"] = "检查异常与重试，运行中不得截断，计划停机后轮换"
    except (OSError, RuntimeError):
        pass  # Optional service. Log visibility cannot decide disk capacity.
    host = (retain_bytes, peak_bytes)
    vm = (guest_retain_bytes, guest_peak_bytes)
    for pair in (host, vm):
        if pair == (None, None):
            continue
        if not all(type(n) is int and n >= 0 for n in pair) or not sum(pair):
            raise ValueError("请成对提供非负的长期增量和额外临时峰值，合计须大于零")
    if vm != (None, None):
        if site is not True:
            raise ValueError("核验虚机容量需明确指定 --site")
        available = _guest_free()
        report["guest"] = dict(
            free_gb=available / GB if available is not None else None, **_room(available, *vm, GB)
        )
        # The VM uses a sparse image. Budget host growth conservatively, once.
        host = ((retain_bytes or 0) + guest_retain_bytes, (peak_bytes or 0) + guest_peak_bytes)
    if host != (None, None):
        cost = report["large_task"] = _room(free, *host, _DISK_RESERVE)
        if "guest" in report:
            cost["host_fits"] = cost["fits"]
            cost["fits"] = cost["host_fits"] and report["guest"]["fits"]
    return report


def machine_port(code, nonce):
    """Device preflight, not a load test or a guarantee of restore capacity."""
    from hashlib import sha256

    cores = os.cpu_count()
    disk = shutil.disk_usage(ROOT)
    if not (cores and disk.free > 0 and _writable()):
        return Snapshot("机", nonce, "blocked")
    system = os.uname()
    identity = f"{system.sysname}|{system.machine}|{cores}|{disk.total}"
    return Snapshot("机", nonce, "ready", sha256(identity.encode()).hexdigest())


def deepseek_port(code, nonce):
    """Check both persisted probes and the same account budget, never a live send."""
    if code not in ("专", "快") or os.environ.get("NOVEL_EXECUTION") != "live":
        return Snapshot(code, nonce, "blocked")
    from hashlib import sha256

    from novel.prompts.routes import FLASH, PRO
    from ops.deepseek import readiness

    try:
        proof = readiness()
    except (ValueError, RuntimeError, FileNotFoundError, PermissionError):
        return Snapshot(code, nonce, "blocked")
    if not isinstance(proof, str) or not re.fullmatch("[0-9a-f]{64}", proof):
        return Snapshot(code, nonce, "blocked")
    model = PRO if code == "专" else FLASH
    return Snapshot(code, nonce, "ready", sha256(f"{model}:{proof}".encode()).hexdigest())


def _study_subject():
    """Material scope belongs to the installed project, independent of a paid session."""
    if os.environ.get("NOVEL_EXECUTION") != "live":
        return None
    from novel.bootstrap.deepseek import config

    return config().subject


def study_port(code, nonce):
    """Explicit local check only. No original text, paths or recipient data in the result."""
    if code not in ("摘", "双") or os.environ.get("NOVEL_EXECUTION") != "live":
        return Snapshot(code, nonce, "blocked")
    from dataclasses import asdict

    from novel.bootstrap.deepseek import config
    from novel.core.rights import RightsError
    from novel.core.rights.policy import fingerprint
    from ops.study_packages import reviewed

    try:
        subject = _study_subject()
        if not subject:
            return Snapshot(code, nonce, "blocked")
        sources = reviewed(ROOT / ".local/study", code, subject)
        # Recheck the deployment after reading both packs. A finite retention
        # grant does not cover the current receiver with no guaranteed limit.
        cfg = config()
        if cfg.subject != subject:
            return Snapshot(code, nonce, "changed")
        purposes = {"writer", "review"} if code == "摘" else {"summary"}
        if not purposes.issubset(cfg.gateway.purposes) or any(
            receiver and receiver.retention_seconds is not None
            for source in sources
            for use in source.uses
            for receiver in (use.receiver, use.reviewer)
        ):
            return Snapshot(code, nonce, "local")
    except RightsError as exc:
        if exc.args == ("study_local_only",):
            return Snapshot(code, nonce, "local")
        return Snapshot(code, nonce, "revoked" if exc.args == ("study_revoked",) else "blocked")
    except (FileNotFoundError, ValueError, PermissionError):
        return Snapshot(code, nonce, "blocked")
    version = fingerprint(
        [
            code,
            sorted(
                fingerprint([s.selection.grant.fingerprint, asdict(s.selection.bounds)])
                for s in sources
            ),
        ]
    )
    return Snapshot(code, nonce, "ready", version)


def measure(ports, previous=None):
    """Require the requested resources, and recheck versions across an operation."""
    rows = probe(ports=ports)
    for code in ports:
        if not rows[code]["ready"]:
            raise ValueError(f"资源{code}未就绪")
        if previous is not None and rows[code]["version"] != previous[code]["version"]:
            raise ValueError(f"资源{code}版本发生变化")
    return rows
