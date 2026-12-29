"""Grant-scoped U12 gateway. The creator never receives a storage client."""

from dataclasses import asdict

from pydantic import TypeAdapter

from novel.core.material import TextVersion
from novel.core.rights import Grant, Reader, Reading, Selection, Use, authorize
from novel.core.rights.policy import digest, encode, fingerprint, label, positive, require, utc

from .catalog import Endpoint, Originals, SourceProof, boundary, decode_edition

_grant = TypeAdapter(Grant)


class _Pinned:
    """The same source pins back U12 Package and Authority, including subset recompilation."""

    def __init__(self, service, use, selections, subranges):
        self.subranges = subranges
        self.service = service
        self.use = use
        self.grants = {}
        self.windows = set()
        for item in selections:
            require(type(item) is Selection)
            catalog = item.grant.catalog
            require(self.grants.setdefault(catalog, item.grant) == item.grant, "ambiguous_permit")
            if subranges:
                authorize(item.grant, use, item.bounds, service._now())
            self.windows.add((catalog, item.bounds))

    @boundary
    def require_active(self, grants, *, reading=None):
        with self.service._connect() as db, db.transaction():
            # The initial and final checks serialize with withdrawal, never the S3 retrieval.
            for name in sorted({g.name for g in grants}):
                db.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (name,))
            at = utc(self.service._now())
            for grant in grants:
                require(self.grants.get(grant.catalog) == grant, "wrong_permit")
                require(grant.start <= at < grant.until, "not_current")
                stamp = grant.fingerprint
                require(
                    db.execute(
                        "SELECT 1 FROM archive.visible WHERE stamp=%s AND catalog=%s",
                        (stamp, grant.catalog),
                    ).fetchone(),
                    "inactive_permit",
                )
                if reading:
                    db.execute(
                        "INSERT INTO archive.receipts(stamp,reading) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                        (stamp, reading),
                    )

    @boundary
    def read(self, catalog, bounds):
        require(
            (catalog, bounds) in self.windows
            or self.subranges
            and any(
                version == catalog and parent.covers(bounds) for version, parent in self.windows
            ),
            "unselected_range",
        )
        grant = self.grants[catalog]
        authorize(grant, self.use, bounds, self.service._now())
        stamp = grant.fingerprint
        with self.service._connect() as db:
            row = db.execute(
                "SELECT edition FROM archive.visible WHERE stamp=%s", (stamp,)
            ).fetchone()
        require(row, "inactive_permit")
        directory = decode_edition(row[0]).catalog
        require(directory.fingerprint == catalog, "wrong_edition")
        directory.check_window(bounds)
        store = Originals(self.service._s3, self.service._bucket, stamp)
        version = TextVersion.load(store, directory.original, directory.text)
        return directory.extract(version, bounds)


class Library(Endpoint):
    def _scope(self, use):
        require(
            type(use) is Use and (use.subject, use.project) == (self._subject, self._project),
            "wrong_subject",
        )

    @boundary
    def resolve(self, catalog, permit, revision, use, bounds) -> SourceProof:
        self._scope(use)
        digest(catalog)
        label(permit)
        positive(revision)
        with self._connect() as db:
            row = db.execute(
                """SELECT edition,proposal,terms,stamp FROM archive.visible
                WHERE catalog=%s AND name=%s AND revision=%s""",
                (catalog, permit, revision),
            ).fetchone()
        require(row, "inactive_permit")
        edition = decode_edition(row[0])
        grant = _grant.validate_json(row[2])
        require(
            edition.catalog.fingerprint == catalog == grant.catalog
            and fingerprint(asdict(edition)) == row[1]
            and grant.fingerprint == row[3]
            and (grant.name, grant.revision) == (permit, revision)
            and encode(asdict(grant)) == row[2],
            "invalid_authority",
        )
        edition.catalog.check_window(bounds)
        authorize(grant, use, bounds, self._now())
        return SourceProof(edition, Selection(grant, bounds))

    def reader(self, use, selections, *, subranges=False) -> Reader:
        self._scope(use)
        require(type(selections) is tuple and bool(selections), "empty_request")
        require(type(subranges) is bool)
        pins = _Pinned(self, use, selections, subranges)
        return Reader(pins, pins, self._subject, self._project, self._now)

    def prepare(self, use, selections):
        return self.reader(use, selections).prepare(use, selections)

    def recheck(self, reading, expected, use):
        require(type(reading) is Reading, "reading_changed")
        return self.reader(use, reading.selections).recheck(reading, expected, use)
