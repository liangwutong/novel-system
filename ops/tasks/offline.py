"""Run offline tests under an isolated OS process. This runner has no live mode."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import current_thread, main_thread

from ops.site import probe_port

from . import ROOT, require
from .resources import measure

SITE_PORTS = (55432, 53900)
# Tests that use the project-local database/object store also run in separate
# processes. A resource requirement never grants access to a model endpoint.
SITE_TASKS = frozenset("C01 C03 C04 C08 G04 G05 G15 MC MD ME MG".split())
MODEL_CASES = frozenset(
    {
        "test_case_G06_semantic_tail_overlap_and_input_tokens",
        "test_case_G06_local_role_inversion_and_actual_window",
        "test_case_H01_local_bge_uses_only_authorized_passages",
    }
)


def _name(nodeid):
    file, case = nodeid.split("::", 1)
    name = file.removesuffix(".py").replace("/", ".") + "." + case.replace("::", ".")
    return name.split("[", 1)[0] + "@" + hashlib.sha256(name.encode()).hexdigest()[:16]


def suite(key: str | tuple[str, ...] | None, folder: Path, *, full=False) -> dict:
    """Discover the whole suite. A caller's list of artifacts never narrows collection."""
    import pytest

    # A full run collects everything under network denial before scheduling service cases.
    full = full or key is None
    service_jobs = SITE_TASKS if full else set()
    targets = key if isinstance(key, tuple) else (key,) if key else ()
    groups = {k: {} for k in targets if k not in service_jobs} if isinstance(key, tuple) else {}
    deferred = {}
    selected = {}
    completed = set()
    problems = []

    class Selection:
        @pytest.hookimpl(tryfirst=True)
        def pytest_collection_modifyitems(self, items):
            for item in items:
                name = getattr(item, "originalname", None) or item.name.split("[")[0]
                owners = [
                    task
                    for task in targets
                    if f"case_{task}_" in name or (task == "local-models" and name in MODEL_CASES)
                ]
                if not full and not owners:
                    continue
                marks = {mark.name for mark in item.iter_markers()} & {"offline", "live", "load"}
                if marks != {"offline"}:
                    if owners or not marks or "offline" in marks:
                        raise pytest.UsageError("任务含未标识、跨类别或非离线用例，不能离线运行")
                    continue
                matches = [k for k in service_jobs if f"case_{k}_" in name]
                if full and name in MODEL_CASES:
                    matches.append("local-models")
                if matches:
                    if len(matches) != 1:
                        raise pytest.UsageError("一条用例不能跨多个作品服务任务")
                    deferred.setdefault(matches[0], []).append(_name(item.nodeid))
                    continue
                selected[item.nodeid] = item
                for owner in owners:
                    if owner in groups:
                        groups[owner][item.nodeid] = item
            items[:] = selected.values()

        def pytest_collectreport(self, report):
            if not report.passed:
                problems.append(report.nodeid)

        def pytest_runtest_logreport(self, report):
            if not report.passed or hasattr(report, "wasxfail"):
                problems.append(report.nodeid)
            elif report.when == "call":
                completed.add(report.nodeid)

    code = pytest.main(
        [str(folder), "-q", "--tb=short", "-p", "no:cacheprovider"], plugins=[Selection()]
    )
    only_deferred = code == pytest.ExitCode.NO_TESTS_COLLECTED and not selected and deferred
    require(
        ((code == 0 and selected) or only_deferred)
        and not problems
        and completed == selected.keys(),
        "无用例、收集失败、执行不全或未通过",
    )

    def summary(items):
        return dict(
            tests=[_name(nodeid) for nodeid in items],
            files=sorted({str(i.path.relative_to(folder.resolve())) for i in items.values()}),
            alternate={
                _name(n): i.model_context for n, i in items.items() if hasattr(i, "model_context")
            },
            active={
                _name(n): i.active_observations
                for n, i in items.items()
                if hasattr(i, "active_observations")
            },
            passed=len(items),
            failed=0,
            skipped=0,
            exit=0,
        )

    report = summary(selected)
    if isinstance(key, tuple):
        require(
            all(groups.values()) and set(targets) <= groups.keys() | deferred.keys(),
            "分组任务零发现",
        )
        report["groups"] = {k: summary(items) for k, items in groups.items()}
    if deferred:
        report["deferred"] = deferred
    return report


def isolation(local_ports=()):
    # No listeners or proxies are inherited. Only reviewed loopback services may be added.
    require(
        local_ports in ((), SITE_PORTS) and all(type(p) is int for p in local_ports),
        "未审定的作品服务端口",
    )
    if sys.platform == "darwin":
        profile = "(version 1)(allow default)(deny network*)"
        for port in local_ports:
            profile += f'(allow network-outbound (remote tcp "localhost:{port}"))'
        policy = "macOS deny network*"
        if local_ports:
            policy += " except localhost TCP " + ",".join(map(str, local_ports))
        return ["/usr/bin/sandbox-exec", "-p", profile], policy
    if sys.platform.startswith("linux") and not local_ports:
        return [
            "/usr/bin/unshare",
            "--user",
            "--map-current-user",
            "--net",
            "--",
        ], "Linux network namespace"
    raise ValueError("当前系统没有可用的离线隔离实现，停止运行")


@contextmanager
def _scratch():
    """One home per invocation. Never reclaim another run by age or filename."""

    def interrupted(signum, frame):
        raise SystemExit(128 + signum)

    (ROOT / ".local/tmp").mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        if current_thread() is main_thread():
            for sig in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) == signal.SIG_DFL:
                    stack.callback(signal.signal, sig, signal.signal(sig, interrupted))
        with tempfile.TemporaryDirectory(
            dir=ROOT / ".local/tmp", prefix=f"offline-{os.getpid()}-"
        ) as home:
            yield home


def leftovers():
    """Read-only candidates. Losing the launcher does not prove its workers are gone."""
    for path in (ROOT / ".local/tmp").glob("offline-*"):
        match = re.fullmatch(r"offline-([1-9][0-9]{0,8})-[a-z0-9_]{8}", path.name)
        if not match or path.is_symlink() or not path.is_dir():
            continue
        try:
            os.kill(int(match[1]), 0)  # existence check only
        except ProcessLookupError:
            yield path.name
        except PermissionError:
            continue


def _isolated(key, ports=()):
    args = [key or ""]
    command, policy = isolation(ports)
    with _scratch() as home:
        env = {
            "HOME": home,
            "TMPDIR": home,
            "PATH": os.defpath,
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "UV_OFFLINE": "1",
            "NOVEL_EXECUTION": "offline",
        }
        if ports:
            env.update(
                AWS_EC2_METADATA_DISABLED="true",
                AWS_CONFIG_FILE="/dev/null",
                AWS_SHARED_CREDENTIALS_FILE="/dev/null",
                BOTO_CONFIG="/dev/null",
                AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true",
            )
        result = Path(home) / "report.json"
        proc = subprocess.run(
            [
                *command,
                sys.executable,
                "-B",
                "-m",
                "ops.tasks.offline",
                "--child",
                *args,
                str(result),
            ],
            cwd=ROOT,
            env=env,
            check=False,
        )
        require(proc.returncode == 0 and result.is_file(), "隔离启动或离线用例未通过，停止运行")
        return json.loads(result.read_text()) | {"isolation": policy, "identity": "offline"}


def run(key=None, *, with_site=False):
    """Run network-denied tests first. Opt in to the local integration environment."""
    if key in SITE_TASKS:
        require(with_site, "作品服务测试需要 --with-site")
        before = measure({"服": probe_port.site_port()})
        result = _isolated(key, SITE_PORTS)
        measure({"服": probe_port.site_port()}, before)
        return result
    report = _isolated(key)
    if not with_site or key is not None:
        return report
    for task, expected in report.pop("deferred", {}).items():
        require(task in SITE_TASKS or task == "local-models", "未登记的本地测试")
        extra = run(task, with_site=True)
        require(sorted(expected) == sorted(extra["tests"]), "本地用例发现结果变化")
        report["tests"].extend(extra["tests"])
        report["passed"] += extra["passed"]
        report["files"] = sorted(set(report["files"]) | set(extra["files"]))
        report["isolation"] += f" | {task} {extra['isolation']}"
    return report


if __name__ == "__main__":
    import argparse

    if sys.argv[1:2] == ["--child"]:
        # Child only reports pytest results. The parent enforces OS isolation.
        report = suite(sys.argv[2] or None, ROOT / "tests")
        Path(sys.argv[3]).write_text(json.dumps(report))
    else:
        parser = argparse.ArgumentParser(description="隔离运行离线测试")
        parser.add_argument("task", nargs="?", help="可选测试编号，例如 T01")
        parser.add_argument(
            "--with-site", action="store_true", help="包含本机模型和本地作品服务测试"
        )
        parser.add_argument("--leftovers", action="store_true", help="列出中断后遗留的临时目录")
        args = parser.parse_args()
        if args.leftovers:
            print(json.dumps({"review_only": sorted(leftovers())}))
        else:
            if args.task and not re.fullmatch(r"[A-Z](?:[A-Z]|[0-9]{2})", args.task):
                parser.error("无效测试编号")
            report = run(args.task, with_site=args.with_site)
            print(
                json.dumps(
                    {
                        "passed": report["passed"],
                        "isolation": report["isolation"],
                        "deferred": {k: len(v) for k, v in report.get("deferred", {}).items()},
                    },
                    ensure_ascii=False,
                )
            )
