"""Assemble C01 synthetic integration fixtures. Never import deployment operations in business code."""

import json
import os
from contextlib import ExitStack, contextmanager

from ops.site import BASE

PRIVATE = BASE / "library"
BUCKET = "c01-library-originals"
DATABASE = "library_test"
ROLES = ("stage", "publish", "query")


def _credentials(private, role):
    if role not in ROLES:
        raise ValueError("unknown role")
    file = private / (role + ".json")
    if private.resolve() != private or not file.is_file() or file.stat().st_nlink != 1:
        raise PermissionError("library identity path")
    for path, mode in ((private, 0o700), (file, 0o600)):
        if (
            path.is_symlink()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o777 != mode
        ):
            raise PermissionError("library identity path")
    auth = json.loads(file.read_bytes())
    fields = {"password"} if role == "stage" else {"password", "access", "secret"}
    if (
        not isinstance(auth, dict)
        or auth.keys() != fields
        or not all(isinstance(v, str) and v for v in auth.values())
    ):
        raise PermissionError("invalid library identity")
    return auth


def credentials(role):
    return _credentials(PRIVATE, role)


def database(role):
    return _database(DATABASE, "nls_" + role, credentials(role)["password"])


def _database(name, user, password):
    import psycopg

    return psycopg.connect(
        host="127.0.0.1",
        hostaddr="127.0.0.1",
        port=55432,
        dbname=name,
        user=user,
        password=password,
        sslmode="disable",
        gssencmode="disable",
        passfile="/dev/null",
        autocommit=True,
        connect_timeout=3,
        options="-c statement_timeout=5000",
    )


def client(role):
    return _client(credentials(role))


def _client(auth):
    import boto3
    from botocore.client import Config

    from ops.site.access import URL, local_only

    s3 = boto3.session.Session().client(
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
            read_timeout=5,
            retries={"total_max_attempts": 1},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    s3.meta.events.register("before-send.s3", local_only)
    return s3


@contextmanager
def sandbox(subject, project, now):
    from functools import partial

    from novel.library.rights import Builder, Library, Publisher

    if (
        os.environ.get("NOVEL_EXECUTION") != "offline"
        or os.environ.get("AWS_EC2_METADATA_DISABLED") != "true"
    ):
        raise PermissionError("use the reviewed offline C01 runner")
    with ExitStack() as stack:

        def wire(role):
            s3 = client(role)
            stack.callback(s3.close)
            return partial(database, role), s3, BUCKET, subject, project, now

        yield (
            Builder(partial(database, "stage")),
            Publisher(*wire("publish")),
            Library(*wire("query")),
        )
