"""Immutable source proposals and approval per concrete permission revision."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from functools import wraps

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import TypeAdapter

from novel.core.material import Domain, MaterialError, TextVersion
from novel.core.rights import Action, Catalog, Grant, RightsError, Selection, Use, Window, authorize
from novel.core.rights.policy import encode, fingerprint, label, require, utc


@dataclass(frozen=True, slots=True)
class Edition:
    batch: str
    group: str
    holder: str
    withdrawal: str
    catalog: Catalog

    def __post_init__(self):
        label(self.batch, self.group, self.holder, self.withdrawal)
        require(
            type(self.catalog) is Catalog
            and self.catalog.original.source.domain is Domain.EXTERNAL,
            "external_required",
        )


@dataclass(frozen=True, slots=True)
class SourceProof:
    edition: Edition
    selection: Selection


def boundary(method):
    """Do not leak raw backend errors, SQL or quotations."""

    @wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except RightsError:
            raise
        except (psycopg.Error, ClientError, BotoCoreError):
            raise RightsError("library_unavailable") from None
        except (MaterialError, ValueError, TypeError, KeyError):
            raise RightsError("invalid_source") from None

    return call


class Builder:
    def __init__(self, connect):
        self._connect = connect

    @boundary
    def stage(self, edition: Edition):
        require(type(edition) is Edition)
        c = edition.catalog
        key = c.fingerprint
        stamp = fingerprint(asdict(edition))
        with self._connect() as db:
            row = db.execute(
                """INSERT INTO archive.staged(catalog,proposal,source_id,work_id,revision,edition)
                  VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (key, stamp, c.source_id, c.work_id, c.revision, encode(asdict(edition))),
            )
            if not row.rowcount:
                require(
                    db.execute(
                        "SELECT 1 FROM archive.staged WHERE catalog=%s AND proposal=%s",
                        (key, stamp),
                    ).fetchone(),
                    "edition_conflict",
                )
        return key


class Originals:
    """No key provided by a caller. Each immutable namespace belongs to one grant revision."""

    def __init__(self, s3, bucket, stamp):
        self.s3 = s3
        self.bucket = bucket
        self.stamp = stamp

    def _path(self, ref):
        return {"Bucket": self.bucket, "Key": self.stamp + "/" + ref.sha256}

    def read(self, ref):
        with closing(self.s3.get_object(**self._path(ref))["Body"]) as stream:
            data = stream.read(ref.size + 1)
        ref.verify(data)
        return data

    def install(self, ref, data):
        try:
            self.s3.put_object(**self._path(ref), Body=data, IfNoneMatch="*")
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
        self.read(ref)

    def clean(self, ref):
        self.s3.delete_object(**self._path(ref))
        try:
            self.s3.head_object(**self._path(ref))
        except ClientError as e:
            if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return
            raise
        raise RightsError("cleanup_pending")


class Endpoint:
    def __init__(self, connect, s3, bucket, subject, project, now):
        self._connect = connect
        self._s3 = s3
        self._bucket = bucket
        self._subject = subject
        self._project = project
        self._now = now


class Publisher(Endpoint):
    @contextmanager
    def _exclusive(self, grant):
        # One private, non-pooled autocommit connection per operation. Closing drops the
        # per-name lock. A network transfer never holds a PostgreSQL write transaction.
        with self._connect() as db:
            require(db.autocommit, "autocommit_required")
            db.execute("SELECT pg_advisory_lock(hashtextextended(%s,0))", (grant.name,))
            yield db

    def _authorize_import(self, catalog, grant):
        require(grant.catalog == catalog.fingerprint, "wrong_edition")
        for rule in grant.rules:
            catalog.check_window(rule.bounds)
        start = end = None
        at = self._now()
        for i, line in enumerate(catalog.lines, 1):
            if line.length:
                start = start or i
                end = i
            if i == len(catalog.lines) or catalog.lines[i].gap_before:
                require(start is not None, "empty_section")
                bounds = Window(start, 0, end, catalog.lines[end - 1].length)
                catalog.check_window(bounds)
                for action in (Action.RETAIN, Action.PARSE):
                    authorize(
                        grant, Use(self._subject, self._project, grant.purpose, action), bounds, at
                    )
                start = end = None

    def _current(self, grant):
        # Immutable terms have already been checked. Waiting and I/O can change validity.
        require(grant.start <= utc(self._now()) < grant.until, "not_current")

    @boundary
    def approve(self, edition: Edition, grant: Grant, original: bytes, text: bytes):
        require(type(edition) is Edition and type(grant) is Grant)
        c = edition.catalog
        self._authorize_import(c, grant)
        c.original.verify(original)
        version = TextVersion.from_stored(c.original, c.text, text)
        require(
            len(c.lines) == len(version.paragraphs)
            and all(
                line.sha256 == seg.sha256 and line.length == seg.end - seg.start
                for line, seg in zip(c.lines, version.paragraphs, strict=True)
            ),
            "invalid_directory",
        )
        stamp = grant.fingerprint
        with self._exclusive(grant) as db:
            require(
                db.execute(
                    "SELECT 1 FROM archive.staged WHERE catalog=%s AND proposal=%s",
                    (grant.catalog, fingerprint(asdict(edition))),
                ).fetchone(),
                "not_staged",
            )
            old = db.execute(
                """SELECT revision,stamp,status FROM archive.permits WHERE name=%s
                ORDER BY revision DESC LIMIT 1""",
                (grant.name,),
            ).fetchone()
            self._current(grant)
            if old and old[2] != "clean":
                require(old[1] == stamp and old[2] in ("pending", "active"), "permit_conflict")
                if old[2] == "active":
                    return stamp
            else:
                require(not old or grant.revision > old[0], "stale_permit")
                db.execute(
                    """INSERT INTO archive.permits(name,revision,catalog,stamp,terms,status)
                    VALUES (%s,%s,%s,%s,%s,'pending')""",
                    (grant.name, grant.revision, grant.catalog, stamp, encode(asdict(grant))),
                )
            objects = Originals(self._s3, self._bucket, stamp)
            objects.install(c.original, original)
            if c.text.sha256 != c.original.sha256:
                self._current(grant)
                objects.install(c.text, text)
            self._current(grant)
            db.execute("UPDATE archive.permits SET status='active' WHERE stamp=%s", (stamp,))
        return stamp

    @boundary
    def revoke(self, grant: Grant):
        require(
            type(grant) is Grant
            and (grant.subject, grant.project) == (self._subject, self._project),
            "wrong_subject",
        )
        stamp = grant.fingerprint
        with self._exclusive(grant) as db:
            row = db.execute(
                """SELECT p.status,s.edition FROM archive.permits p
                JOIN archive.staged s USING (catalog) WHERE p.stamp=%s""",
                (stamp,),
            ).fetchone()
            require(row, "unknown_permit")
            if row[0] != "clean":
                db.execute("UPDATE archive.permits SET status='revoked' WHERE stamp=%s", (stamp,))
                c = decode_edition(row[1]).catalog
                require(c.fingerprint == grant.catalog, "wrong_edition")
                objects = Originals(self._s3, self._bucket, stamp)
                objects.clean(c.original)
                if c.original.sha256 != c.text.sha256:
                    objects.clean(c.text)
                db.execute("UPDATE archive.permits SET status='clean' WHERE stamp=%s", (stamp,))
            return tuple(
                r[0]
                for r in db.execute(
                    "SELECT reading FROM archive.receipts WHERE stamp=%s ORDER BY reading", (stamp,)
                )
            )


_edition = TypeAdapter(Edition)


def decode_edition(payload):
    data = _edition.validate_json(payload)
    require(encode(asdict(data)) == payload, "invalid_directory")
    return data
