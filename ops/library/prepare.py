"""Provision the synthetic library or an explicitly selected independent live site. Secrets are never passed on a command line."""

import argparse
import hashlib
import json
import os
import secrets
from pathlib import Path

from ops.site.access import clean_clients, garage
from ops.site.deploy import guest

from . import BUCKET, DATABASE, PRIVATE, ROLES


def sql(commands, db=DATABASE):
    return guest(
        "nerdctl",
        "exec",
        "-i",
        "-u",
        "postgres",
        "c01-db",
        "psql",
        "-X",
        "-Atq",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-d",
        db,
        data=commands,
    )


def scripts():
    items = []
    for step, path in enumerate(sorted(Path(__file__).parent.glob("[0-9][0-9][0-9]*.sql")), 1):
        if int(path.name[:3]) != step:
            raise ValueError("migration order")
        script = path.read_bytes()
        items.append((step, hashlib.sha256(script).hexdigest(), script.decode()))
    return items


def _target(formal):
    if not formal:
        if os.environ.get("NOVEL_EXECUTION") == "live":
            raise PermissionError("explicit formal target required")
        return PRIVATE, DATABASE, BUCKET, "nls_"
    from .formal import config, target

    return target(config())


def migrate(*, initial=False, formal=False):
    # An existing site must match a prefix of the reviewed DDL, including the initial schema.
    _, database, _, prefix = _target(formal)
    entries = scripts()
    execute = sql
    if formal:
        from functools import partial

        execute = partial(sql, db=database)
        bound = []
        for step, _, script in entries:
            rendered = script.replace(DATABASE, database).replace("nls_", prefix)
            bound.append((step, hashlib.sha256(rendered.encode()).hexdigest(), rendered))
        entries = bound
    seen = execute("SELECT step,sha256 FROM public.library_migrations ORDER BY step;").splitlines()
    if (not seen and not initial) or seen != [f"{n}|{h}" for n, h, _ in entries[: len(seen)]]:
        raise ValueError("migration mismatch")
    for number, digest, script in entries[len(seen) :]:
        execute(
            "BEGIN;"
            + script
            + f"INSERT INTO public.library_migrations(step,sha256) VALUES({number},'{digest}');COMMIT;"
        )
    return len(entries)


def setup(*, formal=False):
    private, database, bucket, prefix = _target(formal)
    if formal and (private.exists() or private.is_symlink()):
        raise FileExistsError("restore or migrate existing site")
    clean_clients()
    os.umask(0o077)
    if not sql(f"SELECT 1 FROM pg_database WHERE datname='{database}';", "postgres"):
        sql(f"CREATE DATABASE {database};", "postgres")
    elif formal:
        raise FileExistsError("restore or migrate existing database")
    sql(
        """CREATE TABLE IF NOT EXISTS public.library_migrations(
        step integer PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz DEFAULT now()
    );""",
        database,
    )
    private.mkdir(mode=0o700, exist_ok=not formal)
    if (
        private.is_symlink()
        or private.stat().st_uid != os.getuid()
        or private.stat().st_mode & 0o777 != 0o700
    ):
        raise PermissionError("identity permissions")

    def create(kind, key):
        if not formal:
            try:
                garage(kind, "info", *(["--key-id"] if kind == "key" else []), key)
                return
            except RuntimeError:
                pass
        garage(kind, "create", key)

    create("bucket", bucket)
    for suffix in ROLES:
        name = prefix + suffix
        entry = {"password": secrets.token_hex(32)}
        if suffix != "stage":
            create("key", name)
            entry["access"] = garage("key", "info", "--key-id", name)
            entry["secret"] = garage("key", "info", "--secret-key", name)
            extra = ["--write"] if suffix == "publish" else []
            garage("bucket", "allow", bucket, "--key", name, "--read", *extra)
        if formal:
            sql(f"CREATE ROLE {name} LOGIN PASSWORD '{entry['password']}';", database)
        else:
            sql(f"""
            DO $$ BEGIN
                IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='{name}') THEN
                    CREATE ROLE {name} LOGIN;
                END IF;
            END $$;
            ALTER ROLE {name} PASSWORD '{entry["password"]}';
        """)
        file = private / (suffix + ".new")
        with file.open("x") as f:
            json.dump(entry, f)
        file.replace(private / (suffix + ".json"))

    count = migrate(initial=True, formal=formal)
    versions = sql(
        "SELECT current_setting('server_version_num'),extversion FROM pg_extension WHERE extname='vector';",
        database,
    )
    if not versions.startswith("17") or "|0.8." not in versions:
        raise ValueError("database version")
    print("C01", versions, "schema", count)


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("--migrate", action="store_true")
        parser.add_argument("--formal", action="store_true", help="独立正式库，不更换既有身份")
        args = parser.parse_args()
        if args.migrate:
            print("library schema", migrate(formal=args.formal))
        else:
            setup(formal=args.formal)
    except Exception as exc:
        print("C01 provisioning failed", type(exc).__name__)
        raise SystemExit(1) from None
