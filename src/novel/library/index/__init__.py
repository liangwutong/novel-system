"""C04. Versioned exact PG retrieval. The worker and DB credentials stay outside this module."""

import math
from array import array
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from itertools import batched
from threading import Lock

from novel.core.rights import Action, Reading, Selection, Use, Window
from novel.core.rights.policy import digest, fingerprint, positive, require
from novel.library.evidence.checks import checksum
from novel.library.ingest import Prepared
from novel.library.rights.catalog import boundary

from .documents import attendance, documents, parts
from .text import Lexicon, event_text

__all__ = ["Lexicon", "Index", "IndexRef", "Hit", "event_text"]


@dataclass(frozen=True, slots=True)
class IndexRef:
    version: str
    stamp: str
    build: str
    purpose: str
    mode: str
    encoder: str
    lexicon: str
    bounds: Window
    total: int

    @property
    def key(self):
        return self.version, self.stamp, self.build

    def values(self):
        w = self.bounds
        return (
            *self.key,
            self.purpose,
            self.mode,
            self.encoder,
            self.lexicon,
            w.first,
            w.start,
            w.last,
            w.end,
            self.total,
        )


@dataclass(frozen=True, slots=True)
class Hit:
    ref: IndexRef
    kind: str
    number: int
    part: int
    chapter: int
    bounds: Window
    scenes: tuple[int, ...]
    people: tuple[int, ...]
    score: float
    reading: Reading

    @property
    def version(self):
        return self.ref.version

    @property
    def citation(self):
        return self.reading.citations[0]


def _vector(v):
    require(len(v) == 1024 and abs(math.hypot(*v) - 1) < 1e-5, "invalid_vector")
    return array("f", v)


_queries = ContextVar("query_vectors", default=None)


def query_pool(max_workers):
    """Each search owns a fresh worker pool with a single shared map of query vectors."""
    return ThreadPoolExecutor(
        max_workers=max_workers, initializer=_queries.set, initargs=((Lock(), {}),)
    )


def _query_vector(encoder, version, text):
    # Resolve after any rephrasing, inside each checked semantic lookup.
    lock, vectors = _queries.get() or (nullcontext(), {})
    key = version, text
    with lock:
        value = vectors.get(key)
        if value is None:
            (value,) = encoder.encode((text,))
            value = _vector(value)
        require(version == encoder.version, "index_version")
        vectors[key] = value
        return list(value)


def _encode(encoder, items):
    for group in batched(items, 32):
        vectors = encoder.encode(tuple(text for _, text in group))
        for (key, _), v in zip(group, vectors, strict=True):
            yield key, _vector(v)


def _shape(w):
    return w.first, w.start, w.last, w.end


def _identity(encoder, lexicon, selection, use, records):
    # C03 keys are immutable. Added evidence forms a new generation without changing old rows.
    return fingerprint(
        [
            "c04-1",
            selection.grant.fingerprint,
            asdict(selection.bounds),
            use.mode,
            encoder,
            lexicon.version,
            [(r.kind, r.number) for r in records],
        ]
    )


def insert_parts(cursor, ref, rows):
    cursor.executemany(
        """INSERT INTO archive.index_parts VALUES
          (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s::vector)""",
        ((*ref.key, *key, list(vector)) for key, vector in rows),
    )


def _insert(db, ref, rows, people):
    with db.cursor() as cursor:
        cursor.execute(
            """INSERT INTO archive.index_builds VALUES
            (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            ref.values(),
        )
        if not cursor.rowcount:
            cursor.execute(
                "SELECT * FROM archive.index_builds WHERE catalog=%s AND stamp=%s AND build=%s",
                ref.key,
            )
            require(cursor.fetchone() == ref.values(), "generation_conflict")
            return
        insert_parts(cursor, ref, rows)
        cursor.executemany(
            "INSERT INTO archive.index_people VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            ((*ref.key, person, scene, *_shape(w)) for person, scene, w in people),
        )


class Index:
    def __init__(self, connect, library, encoder, lexicon: Lexicon):
        self.connect = connect
        self.library = library
        self.encoder = encoder
        self.lexicon = lexicon
        digest(encoder.version)

    def _resolve(self, use, selection, *, building=False):
        require(
            type(use) is Use
            and use.receiver is None
            and use.mode in (Action.SEARCH, Action.COMPARE),
            "local_index_required",
        )
        grant = selection.grant
        actions = (Action.PARSE, Action.EMBED, Action.RETAIN, use.mode) if building else (use.mode,)
        for mode in actions:
            proof = self.library.resolve(
                grant.catalog, grant.name, grant.revision, replace(use, mode=mode), selection.bounds
            )
            require(proof.selection == selection, "wrong_permit")
        return proof.edition

    @boundary
    def build(self, use: Use, selection: Selection, *, prepared: Prepared, evidence) -> IndexRef:
        edition = self._resolve(use, selection, building=True)
        grant = selection.grant
        require(
            type(prepared) is Prepared
            and prepared.version == grant.catalog
            and prepared.edition == edition
            and prepared.manifest.evidence == grant.evidence,
            "wrong_edition",
        )
        records = evidence.read(use, selection, verified=True)
        require(
            all(
                x.version == grant.catalog and x.stamp == grant.fingerprint and x.verified
                for x in records
            ),
            "wrong_evidence",
        )
        encoder = self.encoder.version
        build = _identity(encoder, self.lexicon, selection, use, records)
        original = self.library.prepare(replace(use, mode=Action.EMBED), (selection,))
        docs = documents(original, prepared, records)
        rows = list(
            _encode(self.encoder, parts(self.encoder, self.lexicon, docs, edition.catalog.lines))
        )
        require(rows and self.encoder.version == encoder, "embedding_changed")
        ref = IndexRef(
            grant.catalog,
            grant.fingerprint,
            build,
            use.purpose,
            use.mode.value,
            encoder,
            self.lexicon.version,
            selection.bounds,
            len(rows),
        )
        with self.connect() as db, db.transaction():
            db.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (grant.name,))
            _insert(db, ref, rows, attendance(records))
            self._resolve(use, selection, building=True)
        return ref

    def _check(self, use, selection, ref):
        grant = selection.grant
        require(
            (ref.version, ref.stamp, ref.purpose, ref.mode)
            == (grant.catalog, grant.fingerprint, use.purpose, use.mode.value)
            and ref.bounds.covers(selection.bounds),
            "wrong_index_scope",
        )
        require(
            ref.encoder == self.encoder.version and ref.lexicon == self.lexicon.version,
            "index_version",
        )
        self._resolve(use, selection)
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM archive.visible_builds WHERE catalog=%s AND stamp=%s AND build=%s",
                ref.key,
            ).fetchone()
        require(row == ref.values(), "missing_generation")

    @boundary
    def keyword(self, use, selection, ref, text, *, phrase=None, limit=20, kind="original"):
        self._check(use, selection, ref)
        require(phrase is None or type(phrase) is str and phrase.strip(), "invalid_phrase")
        words = self.lexicon.tokens(text)
        if not words:
            return ()
        return self._search(
            use, selection, ref, kind, limit, ts=" | ".join(dict.fromkeys(words)), phrase=phrase
        )

    @boundary
    def semantic(self, use, selection, ref, text, *, kind="original", limit=20):
        self._check(use, selection, ref)
        vector = _query_vector(self.encoder, ref.encoder, text)
        return self._search(use, selection, ref, kind, limit, vector=vector)

    @boundary
    def ordered(self, use, selection, ref, *, scene=None, people=(), limit=20):
        self._check(use, selection, ref)
        return self._search(use, selection, ref, "original", limit, scene=scene, people=people)

    def _search(
        self,
        use,
        selection,
        ref,
        kind,
        limit,
        *,
        scene=None,
        people=(),
        ts=None,
        vector=None,
        phrase=None,
    ):
        positive(limit)
        require(kind in ("original", "scene", "event", "description"), "invalid_kind")
        if scene is not None:
            positive(scene)
        for person in people:
            positive(person)
        with self.connect() as db:
            presence = _attendance(db, ref, selection.bounds)
            scenes = None
            if scene or people or kind in ("scene", "event"):
                scenes = [
                    s
                    for s, persons in presence.items()
                    if (not scene or s == scene) and set(people) <= persons
                ]
                if not scenes:
                    return ()
            hits = []
            query, args = _sql(ref, selection.bounds, kind, scenes, ts, vector)
            offset = 0
            while len(hits) < limit:
                rows = db.execute(query, (*args, limit, offset)).fetchall()
                for n, part, chapter, p, i, q, j, related, sha, score in rows:
                    bounds = Window(p, i, q, j)
                    require(selection.bounds.covers(bounds), "outside_selection")
                    reading = self.library.prepare(use, (Selection(selection.grant, bounds),))
                    citation = reading.citations[0]
                    if kind == "original":
                        require(checksum(citation.quote) == sha, "passage_changed")
                    if phrase is not None and phrase not in citation.quote:
                        continue
                    visible = tuple(sorted(s for s in related if s in presence))
                    persons = tuple(sorted({person for s in visible for person in presence[s]}))
                    hits.append(
                        Hit(
                            ref,
                            kind,
                            n,
                            part,
                            chapter,
                            bounds,
                            visible,
                            persons,
                            float(score),
                            reading,
                        )
                    )
                    if len(hits) == limit:
                        break
                if len(rows) < limit:
                    break
                offset += limit
        self._resolve(use, selection)
        return tuple(hits)


def _attendance(db, ref, w):
    rows = db.execute(
        """SELECT e.number,p.person FROM archive.visible_evidence e
       LEFT JOIN archive.visible_people p ON p.catalog=e.catalog AND p.stamp=e.stamp
             AND p.build=%s AND p.scene=e.number
       WHERE e.catalog=%s AND e.stamp=%s AND e.kind='scene' AND e.verified
         AND (e.first_p,e.start_at)>=(%s,%s) AND (e.last_p,e.end_at)<=(%s,%s)""",
        (ref.build, ref.version, ref.stamp, *_shape(w)),
    )
    occupied = defaultdict(set)
    for scene, person in rows:
        group = occupied[scene]
        if person is not None:
            group.add(person)
    return occupied


def _sql(ref, w, kind, scenes, ts, vector):
    where = """catalog=%s AND stamp=%s AND build=%s AND kind=%s
              AND (first_p,start_at)>=(%s,%s) AND (last_p,end_at)<=(%s,%s)"""
    params = [*ref.key, kind, *_shape(w)]
    if scenes is not None:
        where += " AND scenes && %s::bigint[]"
        params.append(scenes)
    fields = "number,part,chapter,first_p,start_at,last_p,end_at,scenes,digest"
    query = "SELECT " + fields
    score = "0::real"
    if ts:
        where += " AND terms @@ to_tsquery('simple',%s)"
        params.insert(0, ts)
        params.append(ts)
        score = "ts_rank_cd(terms,to_tsquery('simple',%s))"
        query += ", " + score + " AS score FROM archive.visible_parts WHERE " + where
    elif vector is not None:
        # Materialize only the authorized edition, grant, role, representation and bounds.
        query = (
            f"WITH eligible AS MATERIALIZED (SELECT {fields},embedding FROM archive.visible_parts "
            f"WHERE {where}) SELECT {fields},1-(embedding <=> %s::vector) AS score FROM eligible"
        )
        params.append(vector)
    else:
        query += ", " + score + " AS score FROM archive.visible_parts WHERE " + where
    return (
        query + " ORDER BY score DESC,chapter,first_p,start_at,number,part LIMIT %s OFFSET %s",
        params,
    )
