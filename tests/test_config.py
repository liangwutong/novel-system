import json
import logging
import os
import traceback
from dataclasses import FrozenInstanceError, asdict, replace
from pathlib import Path

import pytest

from novel.bootstrap import config
from novel.bootstrap.config import ConfigError, load_config

pytestmark = pytest.mark.offline


def toml(folder, body, name="environment.toml"):
    path = folder / name
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve(), raising=False)
    for key in tuple(os.environ):
        if key.startswith("NOVEL_"):
            monkeypatch.delenv(key)


def deployment(folder, active):
    uid = os.geteuid()
    accounts = {name: uid + n + 1 for n, name in enumerate(SPACES)}
    accounts[active] = uid
    return toml(
        folder,
        'root = "workspace"\n[accounts]\n' + "\n".join(f"{k} = {v}" for k, v in accounts.items()),
        "deployment.toml",
    )


SPACES = ("development", "replay", "live", "production")
KIMI = "https://api.moonshot.cn/v1"


def test_case_U02_default_startup(tmp_path):
    cfg = load_config()
    assert cfg.space == "development"
    assert cfg.workspace == tmp_path.resolve() / "workspace/development"
    assert cfg.subject == f"development:uid:{os.geteuid()}"
    assert cfg.gateway.endpoints == () and cfg.gateway.purposes == ()
    assert not cfg.gateway.outbound and cfg.budget_fen == 0
    assert not list(tmp_path.iterdir())
    assert cfg.startup_report() == {
        "space": cfg.space,
        "subject": cfg.subject,
        "outbound": False,
        "correlation_id": cfg.correlation_id,
        "config_fingerprint": cfg.fingerprint,
    }


def test_case_U02_inconsistent_bindings_rejected_at_construction(tmp_path):
    cfg = load_config(toml(tmp_path, 'space="replay"'))
    actual = load_config()
    for mismatch in (
        {"space": "production"},
        {"space": "production", "run_dir": Path("runs"), "catalog_db": Path("db/catalog.sqlite3")},
        {"subject": actual.subject},
        {"workspace": actual.workspace},
        {"gateway": actual.gateway},
        {"gateway": replace(cfg.gateway, replay=False)},
        {"run_dir": actual.run_dir},
        {"catalog_db": actual.catalog_db},
        {"library": replace(cfg.library, objects=actual.library.objects)},
        {"library": replace(cfg.library, database=actual.library.database)},
    ):
        with pytest.raises(ValueError):
            replace(cfg, **mismatch)
    assert replace(cfg, target_chars=1200).target_chars == 1200


def test_case_U02_layer_order_and_restart(tmp_path, monkeypatch):
    base = toml(tmp_path, 'root="workspace"\nbudget_fen=350\ntarget_chars=100', "base.toml")
    profile = toml(tmp_path, 'space="replay"\nbudget_fen=250\ntarget_chars=200')
    monkeypatch.setenv("NOVEL_RUN_DIR", "runs/one")
    monkeypatch.setenv("NOVEL_TARGET_CHARS", "300")
    monkeypatch.setenv("NOVEL_BUDGET_FEN", "200")
    monkeypatch.setenv("NOVEL_SPACE", "production")
    monkeypatch.setenv("NOVEL_ROOT", "../production")
    path = tmp_path.resolve() / "workspace/replay"
    cfg = load_config(profile, base=base)
    assert cfg.run_dir == path / "runs/one"
    assert (cfg.target_chars, cfg.budget_fen) == (300, 200)
    assert load_config(profile, base=base, environ={}).target_chars == 200
    cli = load_config(profile, base=base, run_dir=Path("runs/two"), target_chars=400, budget_fen=80)
    assert cli.run_dir == path / "runs/two"
    assert (cli.target_chars, cli.budget_fen) == (400, 80)
    assert cli.fingerprint != cfg.fingerprint
    with pytest.raises(ConfigError):
        load_config(profile, base=base, budget_fen=201)
    monkeypatch.chdir(tmp_path.parent)
    again = load_config(profile, base=base, run_dir=path / "runs/one")
    assert cfg.workspace == again.workspace and cfg.subject == again.subject
    assert len(cfg.fingerprint) == 64 and cfg.fingerprint == again.fingerprint
    assert cfg.correlation_id != again.correlation_id


def test_case_U02_isolated_principals_and_services(tmp_path):
    seen = []
    for space in SPACES:
        profile = toml(
            tmp_path,
            f'space="{space}"\npurposes=["compare","writer"]\n[endpoints]\nkimi="{KIMI}"',
        )
        cfg = load_config(profile, base=deployment(tmp_path, space))
        assert not cfg.gateway.outbound
        assert cfg.catalog_db == cfg.workspace / "db/catalog.sqlite3"
        assert cfg.library.objects == cfg.workspace / "library/objects"
        assert cfg.gateway.subject != cfg.library.subject != cfg.subject
        assert cfg.library.purposes == ("compare",)
        assert cfg.gateway.purposes == ("writer",)
        assert "credential_ref" not in repr(asdict(cfg.library))
        assert "objects" not in repr(asdict(cfg.gateway))
        assert cfg.gateway.replay is (space == "replay")
        endpoint = cfg.gateway.endpoints[0]
        assert endpoint.base_url == KIMI
        if space in ("live", "production"):
            assert endpoint.credential_ref == f"novel/{space}/gateway/kimi"
        else:
            assert endpoint.credential_ref is None
        with pytest.raises(FrozenInstanceError):
            cfg.gateway.outbound = True
        with pytest.raises(FrozenInstanceError):
            endpoint.base_url = "https://other.invalid"
        seen.append(cfg)
    for key in ("workspace", "subject", "catalog_db", "fingerprint"):
        assert len({getattr(cfg, key) for cfg in seen}) == 4
    assert len({cfg.library.database for cfg in seen}) == 4


@pytest.mark.parametrize("space", ["live", "production"])
def test_case_U02_account_required(tmp_path, space):
    profile = toml(tmp_path, f'space="{space}"')
    with pytest.raises(ConfigError):
        load_config(profile)
    with pytest.raises(ConfigError):
        load_config(profile, base=deployment(tmp_path, "replay"))
    duplicate = toml(
        tmp_path,
        "[accounts]\n" + "\n".join(f"{s}={os.geteuid()}" for s in SPACES),
        "duplicate.toml",
    )
    with pytest.raises(ConfigError):
        load_config(profile, base=duplicate)


@pytest.mark.parametrize(
    "field",
    [
        'catalog_db="../production/db/catalog.sqlite3"',
        'catalog_db="db/../../production/db/catalog.sqlite3"',
        'catalog_db="/production/db/catalog.sqlite3"',
        'catalog_db="books/other.sqlite3"',
        'run_dir="../production/runs"',
        'root="production"',
        "outbound=true",
        'transport="live"',
        'subject="production:uid:1"',
        'purposes=["compare","compare"]',
        'purposes=["read_everything"]',
        'purposes="compare"',
        "budget_fen=true",
        "budget_fen=-1",
        "budget_fen=0.1",
        'budget_fen="5元"',
        "target_chars=0",
        'target_chars="1"',
        "target_chars=false",
        '[endpoints]\nkimi="https://api.moonshot.cn.evil.invalid/v1"',
        '[endpoints]\nkimi="https://api.moonshot.cn@evil.invalid/v1"',
        '[endpoints]\ndeepseek="https://api.moonshot.cn/v1"',
        '[endpoints]\nqwen="https://dashscope.aliyuncs.com/compatible-mode/v1"',
        '[endpoints]\nunknown="https://api.deepseek.com"',
    ],
)
def test_case_U02_invalid_profile(tmp_path, field):
    with pytest.raises(ConfigError):
        load_config(toml(tmp_path, 'space="replay"\n' + field))


def test_case_U02_qwen_only_pinned_host(tmp_path):
    base = toml(tmp_path, 'qwen_host="dashscope.aliyuncs.com"', "base.toml")
    profile = toml(
        tmp_path,
        'space="replay"\n[endpoints]\n'
        'qwen="https://dashscope.aliyuncs.com/compatible-mode/v1"\n'
        'deepseek="https://api.deepseek.com"',
    )
    cfg = load_config(profile, base=base)
    assert {p.provider for p in cfg.gateway.endpoints} == {"qwen", "deepseek"}
    for host in ("other.invalid", "dashscope.aliyuncs.com@other.invalid", "a/../b"):
        with pytest.raises(ConfigError):
            load_config(profile, base=toml(tmp_path, f'qwen_host="{host}"', "base.toml"))


@pytest.mark.parametrize("book_id", ["", "../b", "a/b", "a\\b", "/tmp/b", "a\x00b", "．．", "b\n"])
def test_case_U02_book_escape(book_id):
    with pytest.raises(ConfigError):
        load_config(book_id=book_id)
    with pytest.raises(ConfigError):
        load_config().book_dir(book_id)


def test_case_U02_workspace_aliases(tmp_path):
    profile = toml(tmp_path, 'space="replay"')
    cfg = load_config(profile)
    assert cfg.book_dir("书-1").parent == cfg.workspace / "books"
    assert cfg.book_dir("B1") != cfg.book_dir("b1")
    production = cfg.workspace.parent / "production"
    production.mkdir(parents=True)
    cfg.workspace.symlink_to(production, target_is_directory=True)
    with pytest.raises(ConfigError):
        load_config(profile)
    cfg.workspace.unlink()
    cfg.catalog_db.parent.mkdir(parents=True)
    cfg.catalog_db.symlink_to(production / "absent.sqlite3")
    with pytest.raises(ConfigError):
        load_config(profile)
    cfg.catalog_db.unlink()
    existing = production / "actual.sqlite3"
    existing.touch()
    cfg.catalog_db.hardlink_to(existing)
    with pytest.raises(ConfigError):
        load_config(profile)
    cfg.catalog_db.unlink()
    book = cfg.book_dir("书-1")
    book.parent.mkdir()
    book.symlink_to(production, target_is_directory=True)
    with pytest.raises(ConfigError):
        load_config(profile, book_id="书-1")
    with pytest.raises(ConfigError):
        cfg.book_dir("书-1")


def test_case_U02_owner_and_write_permissions(tmp_path, monkeypatch):
    cfg = load_config()
    cfg.workspace.mkdir(parents=True)
    cfg.workspace.chmod(0o777)
    with pytest.raises(ConfigError):
        load_config()
    cfg.workspace.chmod(0o700)
    assert load_config().fingerprint == cfg.fingerprint
    other = os.geteuid() + 1
    monkeypatch.setattr(os, "geteuid", lambda: other)
    with pytest.raises(ConfigError):
        load_config()


def test_case_U02_secret_free_reports_errors_and_logs(tmp_path, caplog, capsys):
    probes = ("TEST_ONLY_CREDENTIAL_9X3", "账册上的旧印已经淡了")
    caplog.set_level(logging.INFO, logger="novel.bootstrap.config")
    cfg = load_config(environ={"NOVEL_API_KEY": probes[0], "NOVEL_TEXT": probes[1]})
    assert cfg.fingerprint == load_config().fingerprint
    reports = [str(cfg), json.dumps(cfg.startup_report(), ensure_ascii=False)]
    for probe in probes:
        for body in (f'secret="{probe}"', f'"{probe}', f'budget_fen="{probe}"'):
            with pytest.raises(ConfigError) as exc:
                load_config(toml(tmp_path, f'space="replay"\n{body}'))
            assert exc.value.__context__ is None
            reports.extend(traceback.format_exception(exc.value))
            assert exc.value.correlation_id in caplog.text
    out = capsys.readouterr()
    assert not out.out and not out.err
    assert cfg.correlation_id in caplog.text
    assert not any(p in "".join(reports) + caplog.text for p in probes)
    assert all(not record.exc_info for record in caplog.records)


def test_case_U02_root_alias_and_tampered_source(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "workspace"
    link.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ConfigError):
        load_config(base=toml(tmp_path, 'root="workspace"'))
    profile = toml(tmp_path, 'space="development"')
    profile.chmod(0o666)
    with pytest.raises(ConfigError):
        load_config(profile)
    profile.chmod(0o600)
    bad = tmp_path / "linked.toml"
    bad.symlink_to(profile)
    with pytest.raises(ConfigError):
        load_config(bad)


def test_case_U02_endpoints_invalid_input_forms(tmp_path):
    for body in (
        "endpoints={kimi=[]}",
        'endpoints={kimi={token="probe"}}',
        'purposes=[["writer"]]',
        "purposes=[1]",
        "purposes=[false]",
    ):
        with pytest.raises(ConfigError):
            load_config(toml(tmp_path, 'space="development"\n' + body))


@pytest.mark.parametrize(
    "env",
    [
        {"NOVEL_BUDGET_FEN": "125元"},
        {"NOVEL_BUDGET_FEN": "-1"},
        {"NOVEL_TARGET_CHARS": "0"},
        {"NOVEL_TARGET_CHARS": "1e6"},
        {"NOVEL_RUN_DIR": "../production/runs/other"},
        {"NOVEL_RUN_DIR": "runs/\udcff"},
    ],
)
def test_case_U02_invalid_environment(env):
    with pytest.raises(ConfigError):
        load_config(environ=env)


@pytest.mark.parametrize("root", ["..", "../escape", "workspace/../escape", "other", ".", ""])
def test_case_U02_no_root_switch(tmp_path, root):
    with pytest.raises(ConfigError):
        load_config(base=toml(tmp_path, f'root="{root}"'))


def test_case_U02_source_hardlink_and_replacement(tmp_path, monkeypatch):
    config_path = toml(tmp_path, 'space="development"')
    copied = tmp_path / "hardlink.toml"
    copied.hardlink_to(config_path)
    with pytest.raises(ConfigError):
        load_config(copied)
    copied.unlink()
    original_open = os.open
    called = []

    def substitute(path, flags, *args, **kwargs):
        if Path(path).name == config_path.name:
            called.append(flags)
            toml(tmp_path, 'space="replay"', "other.toml").replace(config_path)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", substitute)
    with pytest.raises(ConfigError):
        load_config(config_path)
    assert len(called) == 1 and called[0] & os.O_NOFOLLOW


def test_case_U02_source_parent_symlink(tmp_path):
    original = tmp_path / "profiles"
    original.mkdir()
    profile = toml(original, 'space="development"')
    alias = tmp_path / "alias"
    alias.symlink_to(original, target_is_directory=True)
    with pytest.raises(ConfigError):
        load_config(alias / profile.name)
