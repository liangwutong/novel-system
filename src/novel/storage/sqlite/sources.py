"""U04 book-local registration. The caller owns the SQLite transaction."""

import codecs
import json
from hashlib import sha256
from sqlite3 import Connection

from novel.core.material import (
    Domain,
    Kind,
    MaterialError,
    MaterialReader,
    Source,
    Stored,
    TextVersion,
)
from novel.core.material.model import check

_EXTRACTOR = "utf8-v1"
_WHERE = " WHERE book_id=? AND domain=? AND local_id=? AND revision=? AND branch=?"
_KEYS = "book_id,domain,local_id,revision,branch"
_META = (
    "original_address,original_sha256,original_size,text_address,text_sha256,text_size,"
    "extractor,last_paragraph"
)


def _key(conn: Connection, source: Source, branch, final_evidence):
    check(type(source) is Source and type(final_evidence) is bool, "invalid_source")
    identity = conn.execute("SELECT book_id FROM storage_identity WHERE singleton=1").fetchone()
    check(identity is not None and bool(identity[0]), "book_required")
    source.check_scope(identity[0], branch=branch, final_evidence=final_evidence)
    return (
        source.owner_id,
        source.domain.value,
        source.local_id,
        source.revision,
        source.branch or "",
    )


def _mapping(extractor, original, text, locations):
    # A document cannot be re-extracted inside the write lock. Pin the exact mapping
    # accepted from intake, and verify it on every subsequent open.
    check(
        original.source.domain is Domain.COMMISSION
        and extractor in {"docx-v1", "pdf-v1"}
        and type(locations) is tuple
        and locations,
        "unknown_extractor",
    )
    data = json.dumps((extractor, original.sha256, text.sha256, locations), separators=(",", ":"))
    return extractor + ":" + sha256(data.encode()).hexdigest()


def _verify(
    reader: MaterialReader, original: Stored, text: Stored, *, locations=None, document=None
) -> TextVersion:
    check(
        original.kind is Kind.ORIGINAL
        and text.kind is Kind.TEXT
        and original.source == text.source
        and original.address != text.address,
        "source_mismatch",
    )
    raw = reader.read(original)
    original.verify(raw)
    data = reader.read(text)
    if locations is not None:
        if document is not None:
            check(document.original == raw and document.text == data, "unrelated_reading_copy")
        return TextVersion.from_stored(original, text, data, locations=locations)
    # Only commissioned plain text can carry a UTF-8 signature. No newline folding,
    # whitespace trimming or Unicode normalization is allowed in the reading copy.
    if original.source.domain is Domain.COMMISSION:
        raw = raw.removeprefix(codecs.BOM_UTF8)
    check(data == raw, "unrelated_reading_copy")
    return TextVersion.from_stored(original, text, data)


def _paragraphs(version):
    for p in version.paragraphs:
        yield p.number, p.start, p.end, p.location, p.sha256


def _metadata(version, extractor):
    original, text = version.original, version.text
    return (
        original.address,
        original.sha256,
        original.size,
        text.address,
        text.sha256,
        text.size,
        extractor,
        len(version.paragraphs) or None,
    )


def _entry(conn, key):
    row = conn.execute("SELECT " + _META + " FROM sources" + _WHERE, key).fetchone()
    return tuple(row) if row is not None else None


def _check_mapping(conn, key, version):
    rows = conn.execute(
        "SELECT paragraph_no,start_cp,end_cp,location,sha256 FROM source_paragraphs"
        + _WHERE
        + " ORDER BY paragraph_no",
        key,
    )
    for expected in _paragraphs(version):
        actual = rows.fetchone()
        check(actual is not None and tuple(actual) == expected, "paragraph_mismatch")
    check(rows.fetchone() is None, "paragraph_mismatch")


def register(
    conn: Connection,
    reader: MaterialReader,
    original: Stored,
    text: Stored,
    *,
    branch: str | None = None,
    document=None,
) -> TextVersion:
    """Verify local files, bind one immutable revision and its exact paragraph mapping."""
    check(conn.in_transaction, "transaction_required")
    check(type(original) is Stored and type(text) is Stored, "invalid_reference")
    key = _key(conn, original.source, branch, False)
    extractor, locations = _EXTRACTOR, None
    if document is not None and document.extractor != _EXTRACTOR:
        locations = document.locations
        extractor = _mapping(document.extractor, original, text, locations)
    version = _verify(reader, original, text, locations=locations, document=document)
    fields = _metadata(version, extractor)
    prior = _entry(conn, key)
    if prior is not None:
        check(prior == fields, "source_revision_conflict")
        _check_mapping(conn, key, version)
        return version

    conn.execute(
        f"INSERT INTO sources({_KEYS},{_META}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (*key, *fields),
    )
    conn.executemany(
        f"INSERT INTO source_paragraphs({_KEYS},paragraph_no,start_cp,end_cp,location,sha256)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        ((*key, *row) for row in _paragraphs(version)),
    )
    return version


def load(
    conn: Connection,
    reader: MaterialReader,
    source: Source,
    *,
    branch: str | None = None,
    final_evidence: bool = False,
) -> TextVersion:
    """Read only the registered pair. Usage permission must be checked separately."""
    key = _key(conn, source, branch, final_evidence)
    fields = _entry(conn, key)
    if fields is None:
        raise MaterialError("unregistered_source")
    original = Stored(source, Kind.ORIGINAL, *fields[:3])
    text = Stored(source, Kind.TEXT, *fields[3:6])
    locations = None
    if fields[6] != _EXTRACTOR:
        locations = tuple(
            r[0]
            for r in conn.execute(
                "SELECT location FROM source_paragraphs" + _WHERE + " ORDER BY paragraph_no", key
            )
        )
        name = fields[6].partition(":")[0]
        check(fields[6] == _mapping(name, original, text, locations), "paragraph_mismatch")
    version = _verify(reader, original, text, locations=locations)
    check(fields[7] == (len(version.paragraphs) or None), "paragraph_count_mismatch")
    _check_mapping(conn, key, version)
    return version
