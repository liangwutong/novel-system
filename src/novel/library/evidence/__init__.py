"""A source-scoped graph over exact passages, with separate stage and read roles."""

from dataclasses import replace
from itertools import groupby

from psycopg.types.json import Jsonb

from novel.core.rights import Action, Selection, Use
from novel.core.rights.policy import positive, require
from novel.library.ingest import Prepared
from novel.library.rights.catalog import boundary

from .checks import Entry, checksum, excerpts, locate, validate
from .records import (
    KINDS,
    Awareness,
    Description,
    Disclosure,
    Event,
    Link,
    Located,
    Member,
    Name,
    Process,
    Quote,
    Record,
    Relation,
    Result,
    Scene,
    dependencies,
)

__all__ = [
    "Evidence",
    "Awareness",
    "Description",
    "Disclosure",
    "Event",
    "Link",
    "Located",
    "Member",
    "Name",
    "Process",
    "Quote",
    "Record",
    "Relation",
    "Result",
    "Scene",
]


def _affected(added, area):
    # Exact keys for retries and parents. Expand only invariants spanning multiple rows.
    keys = set(added)
    for (_, n), row in added.items():
        keys.update((target, i) for _, target, i in dependencies(n, row.data))
    kinds, numbers = zip(*sorted(keys), strict=True)
    whole = {k for k in kinds if k in ("member", "link")}
    where = """AND (e.kind=ANY(%s::text[]) OR (e.kind,e.number) IN
                       (SELECT * FROM unnest(%s::text[],%s::bigint[]))"""
    params = [sorted(whole), list(kinds), list(numbers)]
    if area is not None:
        where += """ OR (e.kind='scene' AND (e.last_p,e.end_at)>(%s,%s)
                         AND (e.first_p,e.start_at)<(%s,%s))"""
        params.extend((area.first, area.start, area.last, area.end))
    return where + ")", params


def _load(db, scope, filters, *, stage=False):
    if stage:
        records, spans = "archive.evidence", "archive.passages"
    else:
        records, spans = "archive.visible_evidence", "archive.visible_passages"
    where, params = filters
    params = (*scope, *params)
    # Only fixed table names and filter fragments enter this SQL.
    rows = db.execute(
        f"""
        SELECT e.kind,e.number,e.data::text,e.verified,p.paragraph,p.start_at,p.end_at,p.digest
        FROM {records} e LEFT JOIN {spans} p USING(catalog,stamp,kind,number)
        WHERE e.catalog=%s AND e.stamp=%s {where}
        ORDER BY e.first_p,e.start_at,e.kind,e.number,p.ordinal""",
        params,
    )
    result = {}
    for key, parts in groupby(rows, key=lambda row: row[:2]):
        group = tuple(parts)
        first = group[0]
        require(first[4] is not None, "missing_evidence")
        data = KINDS[key[0]].model_validate_json(first[2])
        result[key] = Entry(data, first[3], tuple(part[4:] for part in group))
    return result


def _insert(db, scope, new):
    rows = []
    quotes = []
    links = []
    for (kind, n), row in new.items():
        key = (*scope, kind, n)
        rows.append(
            (*key, row.verified, Jsonb(row.data.model_dump(mode="json")), *row.first, *row.last)
        )
        quotes.extend((*key, i, *mark) for i, mark in enumerate(row.anchors, 1))
        links.extend((*key, *ref) for ref in dependencies(n, row.data))
    with db.cursor() as c:
        c.executemany("INSERT INTO archive.evidence VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
        c.executemany("INSERT INTO archive.passages VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", quotes)
        c.executemany("INSERT INTO archive.dependencies VALUES (%s,%s,%s,%s,%s,%s,%s)", links)


def _filters(bounds, kind, number, paragraph, person, verified, **references):
    require(kind is None or kind in KINDS, "unknown_kind")
    require((number is None or kind is not None) and type(verified) is bool, "invalid_filter")
    where = """AND (e.first_p,e.start_at)>=(%s,%s) AND (e.last_p,e.end_at)<=(%s,%s)"""
    values = [bounds.first, bounds.start, bounds.last, bounds.end]
    if verified:
        where += " AND e.verified"
    if kind:
        where += " AND e.kind=%s"
        values.append(kind)
    if number is not None:
        positive(number)
        where += " AND e.number=%s"
        values.append(number)
    if paragraph is not None:
        positive(paragraph)
        where += """ AND EXISTS (SELECT FROM archive.visible_passages a
             WHERE (a.catalog,a.stamp,a.kind,a.number)=(e.catalog,e.stamp,e.kind,e.number)
             AND a.paragraph=%s)"""
        values.append(paragraph)
    if person is not None:
        positive(person)
        where += " AND e.data->>'person'=%s"
        values.append(str(person))
    for role, n in references.items():
        if n is not None:
            positive(n)
            where += """ AND EXISTS (SELECT FROM archive.visible_dependencies d
                WHERE (d.catalog,d.stamp,d.kind,d.number)=(e.catalog,e.stamp,e.kind,e.number)
                AND d.target_kind=%s AND d.target=%s)"""
            values.extend([role, n])
    # A visible link must be traceable to both original members inside the same cutoff.
    where += """ AND (e.kind<>'link' OR 2=(
        SELECT count(*) FROM archive.visible_dependencies d JOIN archive.visible_evidence m
          ON (m.catalog,m.stamp,m.kind,m.number)=(d.catalog,d.stamp,d.target_kind,d.target)
        WHERE (d.catalog,d.stamp,d.kind,d.number)=(e.catalog,e.stamp,e.kind,e.number)
          AND (m.first_p,m.start_at)>=(%s,%s) AND (m.last_p,m.end_at)<=(%s,%s)))"""
    values.extend([bounds.first, bounds.start, bounds.last, bounds.end])
    return where, values


class Evidence:
    def __init__(self, connect, library):
        self._connect = connect
        self._library = library

    def _resolve(self, use, selection):
        grant = selection.grant
        proof = self._library.resolve(
            grant.catalog, grant.name, grant.revision, use, selection.bounds
        )
        require(proof.selection == selection, "wrong_permit")
        return proof.edition.catalog

    @boundary
    def write(
        self,
        use: Use,
        selection: Selection,
        batch: tuple[Record, ...],
        *,
        prepared: Prepared,
        responsibility=None,
    ):
        require(
            type(selection) is Selection and type(use) is Use and use.mode == Action.PARSE,
            "parse_required",
        )
        require(
            type(prepared) is Prepared
            and prepared.version == selection.grant.catalog
            and prepared.manifest.evidence == selection.grant.evidence,
            "wrong_edition",
        )
        catalog = self._resolve(use, selection)
        require(
            prepared.edition.catalog == catalog and len(prepared.locations) == len(catalog.lines),
            "wrong_edition",
        )
        retain = replace(use, mode=Action.RETAIN)
        self._resolve(retain, selection)
        parts = excerpts(self._library.prepare(use, (selection,)).citations[0])
        added = locate(batch, selection, parts, catalog, responsibility, prepared)
        grant = selection.grant
        scope = grant.catalog, grant.fingerprint
        with self._connect() as db, db.transaction():
            # Serialize stage appends, and keep revocation out of this short commit.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (scope[1],))
            db.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))", (grant.name,))
            existing = _load(db, scope, _affected(added, responsibility), stage=True)
            validate(existing, added)
            _insert(db, scope, {k: r for k, r in added.items() if k not in existing})
            self._resolve(retain, selection)
        return tuple(added)

    @boundary
    def read(
        self,
        use: Use,
        selection: Selection,
        *,
        kind=None,
        number=None,
        paragraph=None,
        scene=None,
        event=None,
        process=None,
        person=None,
        name=None,
        member=None,
        verified=True,
    ) -> tuple[Result, ...]:
        require(
            type(selection) is Selection
            and type(use) is Use
            and use.receiver is None
            and use.mode in (Action.SEARCH, Action.COMPARE, Action.EMBED),
            "local_query_required",
        )
        self._resolve(use, selection)
        grant = selection.grant
        scope = grant.catalog, grant.fingerprint
        filters = _filters(
            selection.bounds,
            kind,
            number,
            paragraph,
            person,
            verified,
            scene=scene,
            event=event,
            process=process,
            name=name,
            member=member,
        )
        with self._connect() as db:
            entries = _load(db, scope, filters=filters)
        if not entries:
            self._resolve(use, selection)
            return ()
        parts = excerpts(self._library.prepare(use, (selection,)).citations[0])
        results = []
        for (kind, n), row in entries.items():
            quotes = []
            for p, start, end, digest in row.anchors:
                left, line = parts[p]
                require(left <= start < end <= left + len(line), "invisible_evidence")
                text = line[start - left : end - left]
                require(checksum(text) == digest, "evidence_mismatch")
                quotes.append(Located(scope[0], p, text, start, end))
            data = row.data
            if (
                isinstance(data, Scene)
                and data.readable
                and not selection.bounds.covers(data.readable)
            ):
                data = data.model_copy(update={"readable": None})
            if (
                isinstance(data, Member)
                and data.skipped
                and not selection.bounds.covers(data.skipped)
            ):
                data = data.model_copy(update={"skipped": None})
            results.append(Result(kind, n, data, row.verified, tuple(quotes), scope[1]))
        self._resolve(use, selection)
        return tuple(results)
