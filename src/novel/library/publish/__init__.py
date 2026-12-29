"""G04. A builder appends immutable batches. Only the publisher can change the head."""

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import batched

from psycopg.types.json import Jsonb

from novel.core.rights import Action
from novel.core.rights.policy import authorize, digest, positive, require
from novel.library.evidence.records import dependencies
from novel.library.index import _encode, _insert, insert_parts
from novel.library.index.documents import attendance
from novel.library.rights.catalog import boundary

from .manifest import Gap, Recipe, Release, assemble, modes, release

__all__ = ["Builder", "Publication", "Recipe", "Gap", "Release", "Impact"]


def _check(library, use, grant, candidate=None):
    allowed = modes(use, grant)
    window = next(r.bounds for r in grant.rules if r.action == use.mode and r.receiver is None)
    live = library.resolve(grant.catalog, grant.name, grant.revision, use, window)
    require(live.selection.grant == grant, "wrong_permit")
    if candidate is not None:
        require({ref.mode for ref in candidate.indexes} == set(allowed), "missing_mode")
        now = library._now()
        for ref in candidate.indexes:
            live.edition.catalog.check_window(ref.bounds)
            for mode in (Action(ref.mode), Action.PARSE, Action.EMBED, Action.RETAIN):
                authorize(grant, replace(use, mode=mode), ref.bounds, now)


@contextmanager
def _authorized(db, library, use, grant, candidate=None):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (grant.name,))
        _check(library, use, grant, candidate)
        yield
        _check(library, use, grant, candidate)


class Publication:
    def __init__(self, connect, library):
        self.connect = connect
        self.library = library

    @boundary
    def current(self, use, grant):
        with self.connect() as db, _authorized(db, self.library, use, grant):
            row = db.execute(
                "SELECT batch,manifest FROM archive.visible_releases WHERE catalog=%s AND stamp=%s",
                (grant.catalog, grant.fingerprint),
            ).fetchone()
            if not row:
                return None
            current = release(row[1], grant, row[0])
            _check(self.library, use, grant, current)
            return current

    @boundary
    def activate(self, use, grant, batch, *, expected):
        """Use exactly this operation for a rollback. A stale builder cannot win a race."""
        digest(batch)
        if expected is not None:
            digest(expected)
        key = (grant.catalog, grant.fingerprint, batch)
        with self.connect() as db, _authorized(db, self.library, use, grant):
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,3))", (grant.fingerprint,))
            row = db.execute(
                """SELECT manifest FROM archive.release_ready JOIN archive.releases
                        USING(catalog,stamp,batch) WHERE catalog=%s AND stamp=%s AND batch=%s""",
                key,
            ).fetchone()
            require(row, "batch_not_ready")
            target = release(row[0], grant, batch)
            _check(self.library, use, grant, target)
            old = db.execute(
                "SELECT batch FROM archive.release_heads WHERE catalog=%s AND stamp=%s", key[:2]
            ).fetchone()
            current = old[0] if old else None
            if current != batch:
                require(current == expected, "stale_head")
                db.execute(
                    """INSERT INTO archive.release_heads VALUES(%s,%s,%s)
                           ON CONFLICT (catalog,stamp) DO UPDATE SET batch=excluded.batch""",
                    key,
                )
            return target


def _snapshot(db, candidate, meta, rows, revisions, built):
    key = candidate.key
    db.execute(
        "INSERT INTO archive.releases VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (*key, Jsonb(meta)),
    )
    known = {
        (kind, i): rev
        for kind, i, rev in db.execute(
            """SELECT kind,number,digest FROM archive.release_rows WHERE catalog=%s AND stamp=%s
          AND digest=ANY(%s)""",
            (*key[:2], list(revisions.values())),
        )
    }
    fresh = []
    passages = []
    edges = []
    for k, row in rows.items():
        rev = revisions[k]
        if known.get(k) == rev:
            continue
        base = (*key[:2], *k)
        fresh.append(
            (
                *base,
                row.verified,
                Jsonb(row.data.model_dump(mode="json")),
                *row.first,
                *row.last,
                rev,
            )
        )
        passages.extend((*base, i, *a, rev) for i, a in enumerate(row.anchors, 1))
        edges.extend((*base, *ref, rev) for ref in dependencies(k[1], row.data))
    with db.cursor() as c:
        c.executemany(
            "INSERT INTO archive.release_rows VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", fresh
        )
        c.executemany(
            "INSERT INTO archive.release_passages VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", passages
        )
        c.executemany("INSERT INTO archive.release_edges VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", edges)
        c.executemany(
            "INSERT INTO archive.release_members VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            ((*key, *k, rev) for k, rev in revisions.items()),
        )
    # A managed build must not be committed without its release mapping, even on first use.
    for i, ref in enumerate(candidate.indexes):
        _insert(db, ref, (), attendance(built[i % len(built)][1]))
        db.execute(
            "INSERT INTO archive.release_indexes VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*key, ref.build),
        )


def _copy(db, ref, chunk):
    """Copy only identical text encodings within one permit. Lexical fields use the new recipe."""
    missing = []
    for key, text in chunk:
        cursor = db.execute(
            """INSERT INTO archive.index_parts
            SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),p.embedding
            FROM archive.index_parts p JOIN archive.index_builds b USING(catalog,stamp,build)
            WHERE p.catalog=%s AND p.stamp=%s AND p.digest=%s AND b.encoder=%s LIMIT 1""",
            (*ref.key, *key, ref.version, ref.stamp, key[-2], ref.encoder),
        )
        if not cursor.rowcount:
            missing.append((key, text))
    return missing


@dataclass(frozen=True, slots=True)
class Impact:
    changed: tuple[tuple[str, int], ...]
    affected: tuple[tuple[str, int], ...]
    vectors: tuple[tuple[str, int], ...]


class Builder:
    def __init__(self, index):
        self.index = index

    @boundary
    def stage(self, use, grant, *, prepared, result, recipe):
        index = self.index
        candidate, meta, rows, revisions, built = assemble(
            index, use, grant, prepared, result, recipe
        )

        def checkpoint():
            return _authorized(db, index.library, use, grant, candidate)

        with index.connect() as db:
            require(db.autocommit, "autocommit_required")
            db.execute("SELECT pg_advisory_lock(hashtextextended(%s,2))", (grant.fingerprint,))
            with checkpoint():
                if db.execute(
                    """SELECT 1 FROM archive.release_ready
                                WHERE catalog=%s AND stamp=%s AND batch=%s""",
                    candidate.key,
                ).fetchone():
                    return candidate
                _snapshot(db, candidate, meta, rows, revisions, built)
            for i, ref in enumerate(candidate.indexes):
                pieces = built[i % len(built)][0]
                with checkpoint():
                    done = set(
                        db.execute(
                            """SELECT kind,number,part,digest FROM archive.index_parts
                                  WHERE catalog=%s AND stamp=%s AND build=%s""",
                            ref.key,
                        )
                    )
                todo = (item for item in pieces if (*item[0][:3], item[0][-2]) not in done)
                for chunk in batched(todo, 32):
                    with checkpoint():
                        missing = _copy(db, ref, chunk)
                    if missing:
                        unique = {k[-2]: text for k, text in missing}
                        encoded_by_digest = dict(_encode(index.encoder, unique.items()))
                        encoded = [(k, encoded_by_digest[k[-2]]) for k, _ in missing]
                        require(index.encoder.version == ref.encoder, "encoder_changed")
                        with checkpoint(), db.cursor() as c:
                            insert_parts(c, ref, encoded)
            with checkpoint():
                count = db.execute(
                    """SELECT count(*) FROM archive.release_members
                    WHERE catalog=%s AND stamp=%s AND batch=%s""",
                    candidate.key,
                ).fetchone()[0]
                require(count == len(rows), "incomplete_records")
                for ref in candidate.indexes:
                    total = db.execute(
                        """SELECT count(*) FROM archive.index_parts
                        WHERE catalog=%s AND stamp=%s AND build=%s""",
                        ref.key,
                    ).fetchone()[0]
                    require(total == ref.total, "incomplete_index")
                db.execute("INSERT INTO archive.release_ready VALUES (%s,%s,%s)", candidate.key)
        return candidate

    @boundary
    def impact(self, use, grant, before, after, *, paragraph=None):
        if paragraph is not None:
            positive(paragraph)
        for batch in (before, after):
            digest(batch)
        key = (grant.catalog, grant.fingerprint)
        with self.index.connect() as db, _authorized(db, self.index.library, use, grant):
            revisions = defaultdict(dict)
            positions = set()
            downstream = defaultdict(set)
            vectors = defaultdict(dict)
            for batch in (before, after):
                args = (*key, batch)
                row = db.execute(
                    """SELECT manifest FROM archive.releases JOIN archive.release_ready
                   USING(catalog,stamp,batch) WHERE catalog=%s AND stamp=%s AND batch=%s""",
                    args,
                ).fetchone()
                require(row, "batch_not_ready")
                release_info = release(row[0], grant, batch)
                _check(self.index.library, use, grant, release_info)
                revisions[batch] = dict(
                    ((k, n), rev)
                    for k, n, rev in db.execute(
                        "SELECT kind,number,revision FROM archive.release_members WHERE catalog=%s AND stamp=%s AND batch=%s",
                        args,
                    )
                )
                if paragraph is not None:
                    positions.update(
                        db.execute(
                            """SELECT kind,number FROM archive.release_passages
                       JOIN archive.release_members USING(catalog,stamp,kind,number,revision)
                       WHERE catalog=%s AND stamp=%s AND batch=%s AND paragraph=%s""",
                            (*args, paragraph),
                        )
                    )
                for k, n, target, i in db.execute(
                    """SELECT kind,number,target_kind,target FROM archive.release_edges
                   JOIN archive.release_members USING(catalog,stamp,kind,number,revision)
                   WHERE catalog=%s AND stamp=%s AND batch=%s""",
                    args,
                ):
                    if k == "member" and target == "process":
                        downstream[k, n].add((target, i))
                    else:
                        downstream[target, i].add((k, n))
                for k, n, part, sha in db.execute(
                    """SELECT kind,number,part,digest FROM archive.index_parts
                    JOIN archive.release_indexes USING(catalog,stamp,build)
                    WHERE catalog=%s AND stamp=%s AND batch=%s""",
                    args,
                ):
                    vectors[batch][k, n, part] = (sha, release_info.indexes[0].encoder)

        def delta(store):
            a, b = store[before], store[after]
            return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}

        changed = delta(revisions)
        if paragraph is not None:
            changed &= positions
        todo = list(changed)
        hit = set()
        while todo:
            node = todo.pop()
            if node not in hit:
                hit.add(node)
                todo.extend(downstream[node])
        vector = {(k, n) for k, n, _ in delta(vectors)}
        if paragraph is not None:
            vector &= hit | positions | {("original", paragraph)}
        return Impact(tuple(sorted(changed)), tuple(sorted(hit)), tuple(sorted(vector)))
