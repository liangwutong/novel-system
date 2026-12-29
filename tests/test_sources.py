"""U04 schema/port tests with a real SQLite engine and a fresh material directory."""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace

import pytest

from novel.core.material import Domain, Kind, MaterialError, Source
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database, migration
from novel.storage.sqlite.sources import load, register

pytestmark = pytest.mark.offline
BOOK = "书甲"
SUBJECT = "development:uid:101"
SOURCE = Source(Domain.COMMISSION, BOOK, 1, 0)
BODY = "😀甲\r\n\n甲！".encode()


@contextmanager
def migrated_connection(path, book_id):
    # Direct connections allow fault injection and explicit rollback in schema tests.
    migration.initialize(path, migration.Identity(SUBJECT, book_id), timeout=5, min_free=0)
    with closing(migration.connect(path, write=True)) as conn:
        assert all(
            row["strict"] == 1
            for row in conn.execute("PRAGMA table_list")
            if not row["name"].startswith("sqlite_")
        )
        yield conn


@pytest.fixture
def book(tmp_path):
    with migrated_connection(tmp_path / "book.sqlite3", BOOK) as db:
        db.execute("BEGIN IMMEDIATE")
        yield db


@pytest.fixture
def store(tmp_path):
    return LocalMaterialStore(tmp_path / "book", BOOK)


def pair(store, source=SOURCE, body=BODY, *, bom=False):
    raw = b"\xef\xbb\xbf" + body if bom else body
    return store.put(source, Kind.ORIGINAL, raw), store.put(source, Kind.TEXT, body)


def test_case_U04_source_roundtrip_after_reopen(tmp_path, store):
    path = tmp_path / "book.sqlite3"
    refs = pair(store, bom=True)
    with Database(path, subject=SUBJECT, book_id=BOOK) as db:
        registered = db.write(lambda conn: register(conn, store, *refs))
        quote = registered.excerpt(1, 0, 3, 2)
    with Database(path, subject=SUBJECT, book_id=BOOK) as db:
        recovered = db.read(lambda conn: load(conn, store, SOURCE))
    assert recovered == registered
    assert recovered.verify(quote).encode() == BODY


def test_case_U04_source_replay_coordinates_and_transaction(book, store):
    refs = pair(store, bom=True)
    saved = register(book, store, *refs)
    assert book.in_transaction
    assert register(book, store, *refs) == saved
    assert book.execute("SELECT count(*) FROM sources").fetchone()[0] == 1
    assert book.execute("SELECT count(*) FROM source_paragraphs").fetchone()[0] == 3
    assert [p.location for p in saved.paragraphs] == ["offset:0", "offset:4", "offset:5"]
    quote = saved.excerpt(1, 1, 3, 1)
    assert load(book, store, SOURCE).verify(quote) == "甲\r\n\n甲"
    book.rollback()
    with pytest.raises(MaterialError):
        load(book, store, SOURCE)
    with pytest.raises(MaterialError):
        register(book, store, *refs)
    assert book.execute("SELECT count(*) FROM sources").fetchone()[0] == 0


def test_case_U04_source_pairs_require_same_edition_and_content(book, store):
    first, text = pair(store)
    other, wrong_text = pair(store, body="不同的原文".encode())
    next_rev = replace(SOURCE, revision=1)
    _, newer = pair(store, next_rev)
    for a, b in (
        (first, wrong_text),
        (other, text),
        (first, newer),
        (text, first),
        (replace(first, address="fake/key"), text),
        (first, replace(text, sha256="a" * 64)),
    ):
        with pytest.raises(MaterialError):
            register(book, store, a, b)
    assert book.execute("SELECT count(*) FROM sources").fetchone()[0] == 0
    register(book, store, first, text)
    with pytest.raises(MaterialError):
        register(book, store, other, wrong_text)
    with pytest.raises(MaterialError):
        load(book, store, next_rev)
    old = load(book, store, SOURCE)
    assert old.original == first and old.text == text
    new = register(book, store, *pair(store, next_rev))
    with pytest.raises(MaterialError):
        new.verify(old.excerpt(1, 0, 1, 1))


def test_case_U04_source_scope_precedes_read(book, store):
    class Forbidden:
        def read(self, ref):
            pytest.fail("跨书、跨分支或外部引用不应触碰原件")

    original, text = pair(store)
    for source in (
        replace(SOURCE, owner_id="书乙"),
        replace(SOURCE, domain=Domain.EXTERNAL),
        replace(SOURCE, domain=Domain.CANDIDATE, branch="乙"),
    ):
        with pytest.raises(MaterialError):
            register(
                book,
                Forbidden(),
                replace(original, source=source),
                replace(text, source=source),
                branch="甲",
            )
        with pytest.raises(MaterialError):
            load(book, Forbidden(), source, branch="甲")
    final = replace(SOURCE, domain=Domain.FINAL)
    register(book, store, *pair(store, final))
    assert load(book, store, final, final_evidence=True).text.source == final
    for branch in ("甲", "乙"):
        draft = replace(SOURCE, domain=Domain.CANDIDATE, branch=branch)
        register(book, store, *pair(store, draft), branch=branch)
        assert load(book, store, draft, branch=branch).text.source == draft
        with pytest.raises(MaterialError):
            load(book, Forbidden(), draft, branch=branch, final_evidence=True)
    assert book.execute("SELECT count(*) FROM sources").fetchone()[0] == 3


@pytest.mark.parametrize("kind", [Kind.ORIGINAL, Kind.TEXT])
def test_case_U04_rechecks_bytes_after_registration(book, store, kind):
    refs = pair(store)
    register(book, store, *refs)
    book.commit()
    file = store.root / next(ref.address for ref in refs if ref.kind is kind)
    file.chmod(0o600)
    file.write_bytes(b"x" * len(BODY))
    with pytest.raises(MaterialError):
        load(book, store, SOURCE)


def test_case_U04_source_guards_and_composite_key(book, store):
    register(book, store, *pair(store))
    for statement in (
        "UPDATE sources SET revision=1",
        "DELETE FROM sources",
        "INSERT OR REPLACE INTO sources SELECT * FROM sources",
        "UPDATE source_paragraphs SET location='offset:7'",
        "DELETE FROM source_paragraphs",
        "INSERT OR REPLACE INTO source_paragraphs SELECT * FROM source_paragraphs",
        "INSERT INTO source_paragraphs VALUES ('书乙','commission',1,0,'',1,0,1,'offset:0',?)",
        "INSERT INTO source_paragraphs VALUES ('书甲','final',1,0,'',1,0,1,'offset:0',?)",
        "INSERT INTO source_paragraphs VALUES ('书甲','commission',1,0,'',4,6,7,'offset:6',?)",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            book.execute(statement, ("a" * 64,) if "?" in statement else ())
    assert not book.execute("PRAGMA foreign_key_check").fetchall()
    load(book, store, SOURCE)


def test_case_U04_snapshot_and_index_require_same_book(book):
    sql = "INSERT INTO book_snapshots VALUES (?,?,0,0,0,0,1,1,1)"
    book.execute(sql, (BOOK, "s0"))
    book.execute("INSERT INTO book_head VALUES (?,?)", (BOOK, "s0"))
    book.execute("INSERT INTO index_watermarks VALUES (?,?,?)", (BOOK, "fts", "s0"))
    for query, args in (
        (sql, ("书乙", "s1")),
        ("INSERT OR REPLACE INTO book_snapshots SELECT * FROM book_snapshots", ()),
        ("UPDATE book_snapshots SET memory=2", ()),
        ("DELETE FROM book_snapshots", ()),
        ("UPDATE book_head SET snapshot_id='s1'", ()),
        ("INSERT INTO index_watermarks VALUES ('书乙','fts','s0')", ()),
        ("UPDATE index_watermarks SET snapshot_id='s1'", ()),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            book.execute(query, args)
    book.execute(sql, (BOOK, "s1"))
    book.execute("UPDATE book_head SET snapshot_id='s1'")
    assert book.execute("SELECT snapshot_id FROM index_watermarks").fetchone()[0] == "s0"


def test_case_U04_catalog_confirmation_bound_to_reservation(tmp_path):
    with migrated_connection(tmp_path / "catalog.sqlite3", "") as catalog:
        entry = (SUBJECT, "req1", "d" * 64, BOOK)
        reserve = "INSERT INTO reservations VALUES (?,?,?,?)"
        confirm = "INSERT INTO confirmations VALUES (?,?,?,?,'ack')"
        with pytest.raises(sqlite3.IntegrityError):
            catalog.execute(confirm, entry)
        catalog.execute(reserve, entry)
        for query, values in (
            (reserve, (SUBJECT, "req2", entry[2], BOOK)),
            (reserve, (SUBJECT, "req1", "a" * 64, "书乙")),
            (confirm, (SUBJECT, "req1", "a" * 64, BOOK)),
            (confirm, ("other", "req1", entry[2], BOOK)),
            (confirm, (SUBJECT, "req1", entry[2], "书乙")),
            ("INSERT OR REPLACE INTO reservations VALUES (?,?,?,?)", entry),
            ("UPDATE reservations SET request_id='req2'", ()),
            ("DELETE FROM reservations", ()),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                catalog.execute(query, values)
        catalog.execute(confirm, entry)
        with pytest.raises(sqlite3.IntegrityError):
            catalog.execute("UPDATE confirmations SET receipt_id='wrong'")
        assert not catalog.execute("PRAGMA foreign_key_check").fetchall()


def test_case_U04_no_commit_with_missing_tail(book, store):
    # Even if a caller suppresses the failed insert, the incomplete source cannot commit.
    book.execute("""
        CREATE TRIGGER interrupt_insert BEFORE INSERT ON source_paragraphs
        WHEN NEW.paragraph_no = 3 BEGIN SELECT RAISE(ABORT, 'interrupted'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        register(book, store, *pair(store))
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        book.commit()
    book.rollback()
    assert book.execute("SELECT count(*) FROM sources").fetchone()[0] == 0


def test_case_U04_read_detects_wrong_original_location(book, store):
    refs = pair(store)
    register(book, store, *refs)
    row = tuple(book.execute("SELECT * FROM sources").fetchone())
    paragraphs = [
        tuple(p) for p in book.execute("SELECT * FROM source_paragraphs ORDER BY paragraph_no")
    ]
    book.rollback()
    # Simulate an older importer that preserved the words but mislabelled their origin.
    book.execute("BEGIN IMMEDIATE")
    book.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
    paragraphs[0] = (*paragraphs[0][:-2], "offset:99", paragraphs[0][-1])
    book.executemany("INSERT INTO source_paragraphs VALUES (?,?,?,?,?,?,?,?,?,?)", paragraphs)
    book.commit()
    with pytest.raises(MaterialError, match="paragraph_mismatch"):
        load(book, store, SOURCE)
