"""C01 live bindings with fake clients and a synthetic deployment, never real services."""

import os
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.bootstrap import config
from novel.core.rights import Action, RightsError, Use, Window
from ops import learning_path, library
from ops.library import formal, prepare
from tests.test_config import deployment, toml

pytestmark = pytest.mark.offline


@pytest.fixture
def site(monkeypatch, tmp_path):
    root = tmp_path.resolve()
    monkeypatch.setattr(config, "_project_root", lambda: root)
    monkeypatch.setenv("NOVEL_EXECUTION", "live")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    for key in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "BOTO_CONFIG"):
        monkeypatch.setenv(key, "/dev/null")
    target = root / ".local/deploy"
    target.mkdir(parents=True)
    base = root / ".local/flash"
    base.mkdir()
    deployment(base, "live")
    profile = toml(
        target, 'space="live"\npurposes=["local_read","compare","annotate"]', "library-live.toml"
    )
    cfg = formal.config()
    assert not cfg.gateway.outbound and cfg.budget_fen == 0
    return cfg, profile


def _now():
    return datetime.now(UTC)


def test_case_C01_formal_independent_identity_and_purpose(site, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("no credential or connection allowed")

    cfg, profile = site
    monkeypatch.setattr(library, "_credentials", forbidden)
    monkeypatch.setattr(library, "_client", forbidden)
    monkeypatch.setattr(library, "_database", forbidden)
    with (
        pytest.raises(PermissionError),
        formal.query(replace(cfg.library, database=library.DATABASE), "自拟", _now),
    ):
        pytest.fail("mismatched scope")
    profile.write_text('space="live"\npurposes=["local_read"]')
    with pytest.raises(PermissionError):
        prepare.setup()
    with pytest.raises(PermissionError), formal.publication(formal.config().library, "自拟", _now):
        pytest.fail("no indexing permission")
    profile.write_text('space="live"\npurposes=["local_read","writer"]')
    with pytest.raises(PermissionError):
        formal.config()
    monkeypatch.setenv("NOVEL_EXECUTION", "offline")
    with pytest.raises(PermissionError), formal.query(cfg.library, "自拟", _now):
        pytest.fail("wrong execution mode")


def test_case_C01_formal_query_is_narrow_and_factories_expire(site, monkeypatch):
    cfg, profile = site
    identity = f"novel_live_{os.geteuid()}"
    expected = profile.parent / identity
    reads, closed = [], []

    def credentials(private, role):
        assert private == expected and private != library.PRIVATE
        reads.append(role)
        return {"password": role, "access": role, "secret": "fixture"}

    def db(name, user, password):
        assert name == identity and user == name + "_" + password
        return password

    def client(auth):
        actor = auth["access"]
        assert actor != "stage"
        return SimpleNamespace(close=lambda: closed.append(actor))

    monkeypatch.setattr(library, "_credentials", credentials)
    monkeypatch.setattr(library, "_database", db)
    monkeypatch.setattr(library, "_client", client)
    with formal.query(cfg.library, "测试项目", _now) as (reader, database):
        assert reader._subject == cfg.subject and reader._project == "测试项目"
        assert reader._bucket == identity.replace("_", "-") + "-originals"
        assert reader._connect() == database("query") == "query"
        encoder = SimpleNamespace(version="e" * 64)
        with pytest.raises(RightsError, match="library_database_required"):
            learning_path.retriever(reader, encoder, None)
        search = learning_path.retriever(reader, encoder, None, database=database)
        assert (
            search.index.connect()
            == search.evidence._connect()
            == search.publication.connect()
            == "query"
        )
        for role in ("stage", "publish", "other"):
            with pytest.raises(PermissionError):
                database(role)
    assert set(reads) == {"query"} and closed == ["query"]
    with pytest.raises(PermissionError):
        database("query")
    with formal.publication(cfg.library, "测试项目", _now) as (store, write):
        stage, approve, active = store
        assert [endpoint._connect() for endpoint in store] == list(library.ROLES)
        assert active._bucket == approve._bucket == reader._bucket
        assert active._subject == approve._subject == cfg.subject
        profile.write_text('space="live"\npurposes=["local_read"]')
        with pytest.raises(PermissionError):
            write("publish")
    assert sorted(closed) == ["publish", "query", "query"]
    with formal.query(formal.config().library, "测试项目", _now) as (local, _):
        use = Use(cfg.subject, "测试项目", "summary", Action.COMPARE)
        with pytest.raises(RightsError, match="library_purpose"):
            local.resolve("c" * 64, "未发", 1, use, Window(1, 0, 1, 1))


def test_case_C01_formal_ddl_scoped_and_never_replaces_a_deployment(site, monkeypatch):
    cfg, profile = site
    name = cfg.library.database
    bucket = name.replace("_", "-") + "-originals"
    calls, objects = [], []

    def sql(command, db=library.DATABASE):
        assert db in ("postgres", name)
        assert (
            library.DATABASE not in command
            and "nls_" not in command
            and "ALTER ROLE" not in command
        )
        calls.append(command)
        return "170000|0.8.0" if "server_version_num" in command else ""

    def garage(*args):
        assert library.BUCKET not in args
        objects.append(args)
        return "synthetic-only"

    monkeypatch.setattr(prepare, "sql", sql)
    monkeypatch.setattr(prepare, "garage", garage)
    monkeypatch.setattr(prepare, "clean_clients", lambda: None)
    old = os.umask(0o077)
    try:
        prepare.setup(formal=True)
        assert f"CREATE DATABASE {name};" in calls
        files = profile.parent / name
        for role in library.ROLES:
            assert (files / (role + ".json")).is_file()
            assert library._credentials(files, role)["password"]
            assert any(f"CREATE ROLE {name}_{role} " in command for command in calls)
        assert ("bucket", "allow", bucket, "--key", name + "_query", "--read") in objects
        assert (
            "bucket",
            "allow",
            bucket,
            "--key",
            name + "_publish",
            "--read",
            "--write",
        ) in objects
        assert not any(name + "_stage" in entry for entry in objects)
        for _, _, template in prepare.scripts():
            rendered = template.replace("library_test", name).replace("nls_", name + "_")
            digest = sha256(rendered.encode()).hexdigest()
            assert any(rendered in command and digest in command for command in calls)
        calls.clear()
        objects.clear()
        with pytest.raises((PermissionError, FileExistsError)):
            prepare.setup(formal=True)
        assert not calls and not objects
        with pytest.raises(ValueError, match="migration mismatch"):
            prepare.migrate(formal=True)
        assert len(calls) == 1 and calls[0].startswith("SELECT") and not objects
    finally:
        os.umask(old)
