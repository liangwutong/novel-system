"""Read-only field checks for the isolated c01 synthetic probe. Never print key material."""

import hashlib
import json
import os
from contextlib import closing

import boto3
import psycopg
from botocore.client import Config
from botocore.exceptions import ClientError

from . import BASE
from .deploy import LOCK, guest

PRIVATE = BASE / "private"
BUCKET = "c01-probe"
URL = "http://127.0.0.1:53900"
ACTORS = ("writer", "reader", "revoked")
DRAFT = "自拟探针：沈禾递交旧册，许川记下页码。"
ROW = "SELECT id,body,vec <=> '[1,0,0]' AS d FROM public.c01_probe ORDER BY n DESC LIMIT 1"


def clean_clients():
    # Dedicated helper process only; never inherit cloud credentials or proxy settings.
    for var in list(os.environ):
        if var.startswith(("AWS_", "PG", "BOTO_")) or var.lower().endswith("_proxy"):
            del os.environ[var]
    os.environ.update(
        AWS_EC2_METADATA_DISABLED="true",
        AWS_CONFIG_FILE="/dev/null",
        AWS_SHARED_CREDENTIALS_FILE="/dev/null",
        BOTO_CONFIG="/dev/null",
        AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true",
    )


def must(value, reason):
    if not value:
        raise ValueError(reason)


def garage(*args):
    return guest("nerdctl", "exec", "c01-s3", "/garage", "-c", "/init/garage.toml", *args)


def load(actor):
    must(actor in ACTORS, "actor")
    path = PRIVATE / (actor + ".json")
    for f, mode in ((PRIVATE, 0o700), (path, 0o600)):
        must(
            not f.is_symlink()
            and f.stat().st_uid == os.getuid()
            and f.stat().st_mode & 0o777 == mode,
            "private mode",
        )
    return json.loads(path.read_bytes())


def pg(actor):
    return psycopg.connect(
        host="127.0.0.1",
        hostaddr="127.0.0.1",
        port=55432,
        dbname="probe",
        user="c01_" + actor,
        password=load(actor)["password"],
        passfile="/dev/null",
        sslmode="disable",
        gssencmode="disable",
        connect_timeout=3,
        autocommit=True,
        options="-c statement_timeout=4000",
    )


def local_only(request, **_):
    must(request.url.startswith(URL + "/"), "nonlocal request")


def s3(actor):
    auth = load(actor)
    client = boto3.client(
        "s3",
        endpoint_url=URL,
        region_name="garage",
        aws_access_key_id=auth["access"],
        aws_secret_access_key=auth["secret"],
        config=Config(
            proxies={},
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=4,
            retries={"total_max_attempts": 1},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    client.meta.events.register("before-send.s3", local_only)
    return client


def denied(action):
    try:
        action()
    except psycopg.errors.InsufficientPrivilege:
        return
    except ClientError as e:
        if (
            e.response["ResponseMetadata"]["HTTPStatusCode"] == 403
            and e.response["Error"]["Code"] == "AccessDenied"
        ):
            return
        raise
    raise ValueError("missing denial")


def read(actor):
    with pg(actor) as db:
        key, body, distance = db.execute(ROW).fetchone()
    must(
        body.startswith(DRAFT)
        and hashlib.sha256(body.encode()).hexdigest() == key
        and distance == 0,
        "PG and vector",
    )
    with closing(s3(actor)) as client:
        with closing(client.get_object(Bucket=BUCKET, Key=key)["Body"]) as stream:
            must(stream.read(1024) == body.encode(), "S3 object")
    return key


def revoked():
    with pg("revoked") as db:
        denied(lambda: db.execute(ROW))
    with pg("reader") as db:
        key = db.execute(ROW).fetchone()[0]
    with closing(s3("revoked")) as client:
        denied(lambda: client.get_object(Bucket=BUCKET, Key=key))


def observe():
    # Live container identities, versions, role privileges and a cross-store sample. No writes.
    for section, svc, inner, host in (
        ("database", "db", 5432, 55432),
        ("objects", "s3", 3900, 53900),
    ):
        out = guest(
            "nerdctl",
            "inspect",
            "--format",
            "{{.Image}} {{.State.Running}} {{json .NetworkSettings.Ports}}",
            "c01-" + svc,
        )
        img, running, mapping = out.split(" ", 2)
        if running != "true":
            raise ConnectionError("stopped")
        must(img == LOCK[section]["image"].split("@")[1], "changed")
        must(
            json.loads(mapping)
            == {f"{inner}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(host)}]},
            "ports",
        )
    policies = {}
    for line in garage("bucket", "info", BUCKET).splitlines():
        row = line.split()
        if len(row) == 3 and row[2].startswith("c01_"):
            policies[row[2]] = row[0]
    must(policies == {"c01_reader": "R", "c01_writer": "RW"}, "S3 privilege")
    networks = json.loads(
        guest("nerdctl", "network", "inspect", "--mode", "native", "c01_pg", "c01_s3")
    )
    must({n["CNI"]["name"] for n in networks} == {"c01_pg", "c01_s3"}, "networks")
    for item in networks:
        bridge = item["CNI"]["plugins"][0]
        must(not bridge.get("ipMasq") and not bridge["ipam"].get("routes"), "outbound route")
    with pg("reader") as db:
        version = db.info.server_version
        vector = db.execute(
            "SELECT extversion FROM pg_extension WHERE extname='vector'"
        ).fetchone()[0]
        started = db.execute("SELECT pg_postmaster_start_time()").fetchone()[0].isoformat()
        for who in ACTORS:
            perms = db.execute(
                """SELECT has_table_privilege(%s,'public.c01_probe','SELECT'),
                    has_table_privilege(%s,'public.c01_probe','INSERT'),
                    has_table_privilege(%s,'public.c01_probe','UPDATE,DELETE,TRUNCATE')""",
                ("c01_" + who,) * 3,
            ).fetchone()
            must(perms == (who != "revoked", who == "writer", False), "PG privilege")
    s3version = garage("--version").split()[1]
    must(version // 10000 == 17 and vector.startswith("0.8.") and s3version == "v2.6.0", "changed")
    sample = read("reader")
    must(read("writer") == sample, "reader and writer mismatch")
    revoked()
    versions = [version, vector, s3version, LOCK["database"]["image"], LOCK["objects"]["image"]]
    digest = hashlib.sha256(json.dumps(versions, separators=(",", ":")).encode()).hexdigest()
    return {
        "postgres": version,
        "vector": vector,
        "garage": s3version,
        "version": digest,
        "started": started,
        "sample": sample,
    }


def state():
    """Fresh, sanitized output only; check never writes or renews a credential."""
    try:
        return "ready", observe()["version"]
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.InvalidPassword):
        return "revoked", ""
    except ClientError as err:
        if err.response["Error"]["Code"] in {"AccessDenied", "InvalidAccessKeyId"}:
            return "revoked", ""
        return "blocked", ""
    except ValueError as exc:
        if str(exc) == "changed":
            return "changed", ""
        if str(exc) in {"PG privilege", "S3 privilege"}:
            return "revoked", ""
        return "blocked", ""
    except Exception:
        return "offline", ""


if __name__ == "__main__":
    clean_clients()
    print(json.dumps(state(), separators=(",", ":")))
