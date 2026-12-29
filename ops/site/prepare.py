"""Provision isolated test actors and exercise real revocation and restart recovery."""

import hashlib
import json
import os
import secrets
import sys
import time
from contextlib import closing

from .access import (
    ACTORS,
    BUCKET,
    DRAFT,
    PRIVATE,
    clean_clients,
    denied,
    garage,
    must,
    observe,
    pg,
    read,
    revoked,
    s3,
)
from .deploy import compose, guest


def admin(sql):
    return guest(
        "nerdctl",
        "exec",
        "-i",
        "-u",
        "postgres",
        "c01-db",
        "psql",
        "-X",
        "-q",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-d",
        "probe",
        data=sql,
    )


def create_actors():
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    must(
        not PRIVATE.is_symlink()
        and PRIVATE.stat().st_uid == os.getuid()
        and PRIVATE.stat().st_mode & 0o777 == 0o700,
        "private mode",
    )
    try:
        garage("bucket", "info", BUCKET)
    except RuntimeError:
        garage("bucket", "create", BUCKET)
    admin("""
    CREATE EXTENSION IF NOT EXISTS vector;
    REVOKE CREATE ON SCHEMA public FROM PUBLIC;
    REVOKE ALL ON DATABASE probe FROM PUBLIC;
    CREATE TABLE IF NOT EXISTS public.c01_probe(
        n bigint GENERATED ALWAYS AS IDENTITY,
        id text PRIMARY KEY, body text NOT NULL, vec vector(3) NOT NULL
    );
    REVOKE ALL ON TABLE public.c01_probe FROM PUBLIC;
    """)
    for actor in ACTORS:
        role = "c01_" + actor
        try:
            garage("key", "info", "--key-id", role)
        except RuntimeError:
            garage("key", "create", role)
        entry = {
            "password": secrets.token_hex(32),
            "access": garage("key", "info", "--key-id", role),
            "secret": garage("key", "info", "--secret-key", role),
        }
        must(all(v and v.isalnum() for v in entry.values()), "key format")
        admin(f"""
        DO $$ BEGIN
            IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='{role}') THEN
                CREATE ROLE {role} LOGIN;
            END IF;
        END $$;
        ALTER ROLE {role} PASSWORD '{entry["password"]}';
        GRANT CONNECT ON DATABASE probe TO {role};
        GRANT USAGE ON SCHEMA public TO {role};
        GRANT SELECT{",INSERT" if actor == "writer" else ""} ON public.c01_probe TO {role};
        """)
        extra = ["--write"] if actor == "writer" else []
        garage("bucket", "allow", BUCKET, "--key", role, "--read", *extra)
        tmp = PRIVATE / (actor + ".new")
        with tmp.open("x") as f:
            json.dump(entry, f)
        tmp.replace(PRIVATE / (actor + ".json"))
    print("isolated probe identities configured")


def exercise():
    body = DRAFT + secrets.token_hex(8)
    key = hashlib.sha256(body.encode()).hexdigest()
    with pg("writer") as db:
        db.execute(
            "INSERT INTO public.c01_probe (id,body,vec) VALUES (%s,%s,'[1,0,0]')", (key, body)
        )
    with closing(s3("writer")) as client:
        client.put_object(Bucket=BUCKET, Key=key, Body=body.encode())
    for who in ACTORS:
        must(read(who) == key, "initial read")
    print("PG and S3 independent read-after-write verified")
    with pg("reader") as db:
        denied(
            lambda: db.execute(
                "INSERT INTO public.c01_probe(id,body,vec) VALUES ('negative','negative','[0,0,1]')"
            )
        )
    with closing(s3("reader")) as client:
        denied(lambda: client.put_object(Bucket=BUCKET, Key="denied", Body=b"negative"))
    print("PG 42501 and S3 403 AccessDenied on read-only writes")


def recover():
    before = observe()
    compose("stop")
    try:
        for kind, op in (
            ("db", lambda: pg("reader")),
            ("s3", lambda: s3("reader").get_object(Bucket=BUCKET, Key=before["sample"])),
        ):
            try:
                op()
            except Exception as e:
                if type(e).__name__ not in (
                    "OperationalError",
                    "EndpointConnectionError",
                    "ConnectionClosedError",
                ):
                    raise
                print(kind, "disconnected", type(e).__name__)
            else:
                raise ValueError("still reachable")
    finally:
        compose("start")
    for i in range(30):
        try:
            after = observe()
            break
        except Exception:
            if i == 29:
                raise
            time.sleep(1)
    must(
        before["started"] != after["started"]
        and before["sample"] == after["sample"]
        and before["version"] == after["version"],
        "restart",
    )
    print("restarted, same PG/S3 sample and original revoked roles confirmed")


if __name__ == "__main__":
    try:
        clean_clients()
        if sys.argv[1:]:
            raise ValueError("no options expected")
        # The temporary actor is provisioned last. Try both revocations even on failed reads.
        try:
            create_actors()
            exercise()
        finally:
            try:
                admin("REVOKE SELECT ON public.c01_probe FROM c01_revoked;")
            finally:
                garage("bucket", "deny", BUCKET, "--key", "c01_revoked", "--read")
        revoked()
        print("PG 42501 and S3 403 AccessDenied after actual revocation")
        recover()
    except Exception as exc:
        t = exc.__traceback__
        while t.tb_next and t.tb_next.tb_frame.f_code.co_filename.endswith(
            ("/access.py", "/prepare.py", "/deploy.py")
        ):
            t = t.tb_next
        print(
            type(exc).__name__,
            t.tb_frame.f_code.co_name,
            t.tb_lineno,
            getattr(exc, "sqlstate", None),
        )
        raise SystemExit(1) from None
