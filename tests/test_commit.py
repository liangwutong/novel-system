"""Book-only transaction tests. The writer has no remote side effects."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import build_runtime
from novel.core.material import Domain, Kind, RecordRef, Request, Source, Versions
from novel.core.runtime import RuntimeViolation
from novel.storage import commit
from novel.storage.material import LocalMaterialStore
from novel.storage.sqlite import Database
from novel.storage.sqlite.sources import register

pytestmark = pytest.mark.offline
BOOK = "雾港"
ORIGIN = Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0)
ACCEPT = Request(BOOK, "run", 1, "submission", ORIGIN, {"outline": "渡口停航"})
OUTPUT = RecordRef(BOOK, "commission", 1, 1)


def accept(c, v):
    return commit.Change(
        replace(v, snapshot_id="s1", commission=1),
        (OUTPUT,),
        mapping=((7, 8),),
        successors=(2, 3),
        effects=(commit.Effect("index", "p1"),),
    )


def never(*args):
    pytest.fail("unexpected call")


@pytest.fixture
def book(tmp_path):
    runtime = build_runtime(load_config())
    with Database(tmp_path / "book.db", subject=runtime.scope.subject, book_id=BOOK) as db:
        yield commit.Committer(db, runtime)


@pytest.fixture
def first(book):
    return book.accept(ACCEPT, reserved_book=BOOK, write=accept)


def test_case_U05_accept_retry_and_scope(book, first):
    assert first == book.accept(ACCEPT, reserved_book=BOOK, write=never)
    assert first.actual == book.current() == book.snapshot("s1")
    assert first.input_sha256 == ACCEPT.fingerprint
    assert first.mapping == ((7, 8),) and first.successors == (2, 3) and first.outputs == (OUTPUT,)
    assert book.runtime.ids.key_for(f"{BOOK}.receipt", first.receipt_id) == first.key
    with pytest.raises(commit.Conflict):
        book.accept(
            replace(ACCEPT, payload={"outline": "渡口复航"}), reserved_book=BOOK, write=never
        )
    with pytest.raises(commit.Conflict):
        book.accept(ACCEPT, reserved_book="错书", write=never)
    with pytest.raises(commit.Conflict):
        book.accept(replace(ACCEPT, request_id="again"), reserved_book=BOOK, write=never)
    runtime = book.runtime
    changed = replace(runtime, scope=replace(runtime.scope, config_fingerprint="f" * 64))
    with pytest.raises(RuntimeViolation):
        commit.Committer(book.db, changed).accept(ACCEPT, reserved_book=BOOK, write=never)


def test_case_U05_serial_retry_and_versions(book, first):
    calls = []

    def write(c, v):
        calls.append(v)
        return commit.Change(replace(v, snapshot_id="s2", plan=1), (RecordRef(BOOK, "plan", 1, 1),))

    req = replace(ACCEPT, expected=first.actual, task_id=2)

    def submit(_):
        return book.apply("plan", req, guard=lambda c: True, write=write)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(submit, range(8)))
    assert calls == [first.actual] and len(set(results)) == 1
    assert book.apply("plan", req, guard=never, write=never) == results[0]
    assert book.snapshot("s1") == first.actual and book.current().plan == 1
    with pytest.raises(commit.Conflict):
        book.apply("memory", req, guard=lambda c: True, write=never)
    with pytest.raises(commit.Conflict):
        # A partial projection must not allow invented snapshots or forged fields.
        forged = replace(req, expected=replace(req.expected, plan=1))
        book.apply(
            "memory", forged, depends=frozenset({"commission"}), guard=lambda c: True, write=never
        )

    def merge(c, v):
        assert v.plan == 1
        return commit.Change(
            replace(v, snapshot_id="s3", memory=1), (RecordRef(BOOK, "memory", 1, 1),)
        )

    applied = book.apply(
        "memory", req, depends=frozenset({"commission"}), guard=lambda c: True, write=merge
    )
    assert applied.actual.plan == applied.actual.memory == 1
    assert book.snapshot("s2") == results[0].actual
    assert book.accept(ACCEPT, reserved_book=BOOK, write=never) == first


@pytest.mark.parametrize(
    "failure",
    ["expired", "lost", "backward", "skip", "normal_lock", "accept", "duplicate", "foreign"],
)
def test_case_U05_reject_and_rollback(book, first, failure):
    req = replace(ACCEPT, expected=first.actual, request_id="r2")

    def allowed(c):
        return failure != "expired" and (
            failure != "lost" or not c.execute("SELECT 1 FROM index_watermarks").fetchone()
        )

    def write(c, v):
        assert failure not in ("expired", "normal_lock", "accept")
        c.execute("INSERT INTO index_watermarks VALUES(?,?,?)", (BOOK, "fts", "s1"))
        out = replace(OUTPUT, book_id="异书") if failure == "foreign" else OUTPUT
        new = replace(
            v,
            snapshot_id="s2",
            commission=0 if failure == "backward" else 1,
            last_chapter=int(failure == "skip"),
        )
        return commit.Change(new, (out,), successors=(4, 4) if failure == "duplicate" else ())

    operation = {"normal_lock": "lock", "accept": "accept"}.get(failure, "change")
    with pytest.raises((commit.Conflict, sqlite3.IntegrityError)):
        book.apply(operation, req, guard=allowed, write=write)
    assert book.current() == first.actual and len(book.runtime.ids.records()) == 1
    assert not book.db.read(lambda c: c.execute("SELECT 1 FROM index_watermarks").fetchone())


def test_case_U05_chapter_exclusive_and_immutable(book, first, tmp_path):
    final = Source(Domain.FINAL, BOOK, 1, 1)
    store = LocalMaterialStore(tmp_path / "text", BOOK)
    body = "停航的第三天，船家来还钱。".encode()
    pair = tuple(store.put(final, k, body) for k in (Kind.ORIGINAL, Kind.TEXT))
    req = replace(ACCEPT, expected=first.actual, payload={"final": [1, 1, pair[1].sha256]})

    def write(c, v):
        register(c, store, *pair)
        return commit.Change(
            replace(v, snapshot_id="s2", last_chapter=1), (RecordRef(BOOK, "chapter", 1, 1),)
        )

    wrong = replace(req, payload={"final": [1, 1, "0" * 64]})
    with pytest.raises(commit.Conflict):
        book.lock(wrong, guard=lambda c: True, write=write)
    assert not book.db.read(lambda c: c.execute("SELECT 1 FROM sources").fetchone())
    locked = book.lock(req, guard=lambda c: True, write=write)
    assert locked.actual.last_chapter == 1
    assert book.lock(req, guard=never, write=never) == locked
    for sql in (
        "UPDATE chapters SET chapter_no=2",
        "DELETE FROM chapters",
        "INSERT OR REPLACE INTO chapters SELECT * FROM chapters",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            book.db.write(lambda c, sql=sql: c.execute(sql).rowcount)


def test_case_U05_outbox_recovers_lost_ack_and_reuses(book, first):
    applied = {}

    class Index:
        def lookup(self, job):
            assert book.current() == first.actual
            return applied.get(job.id)

        def apply_once(self, job):
            assert job.ref == "p1" and job.kind == "index" and job.id not in applied
            # Writes through the same DB are possible only after commit.
            book.db.write(
                lambda c: (
                    c.execute(
                        "INSERT INTO index_watermarks VALUES(?,?,?)", (BOOK, "fts", "s1")
                    ).rowcount
                )
            )
            applied[job.id] = "ok"
            raise ConnectionError

    (job,) = commit.pending(book.db)
    assert job.receipt_id == first.receipt_id
    with pytest.raises(ConnectionError):
        commit.deliver(book.db, job.id, Index())
    assert commit.pending(book.db) == (job,)
    assert commit.deliver(book.db, job.id, Index()) == "ok"
    assert commit.pending(book.db) == ()
    assert commit.deliver(book.db, job.id, None) == "ok"
    assert len(applied) == 1
    with pytest.raises(commit.Conflict):
        commit.deliver(book.db, "unknown", None)


def test_case_U05_replay_facts_are_immutable(book, first):
    assert book.lookup("accept", ACCEPT) == first
    bad = replace(ACCEPT, request_id="bad", expected=first.actual)
    with pytest.raises(commit.Conflict, match="duplicate_output"):
        book.apply(
            "review",
            bad,
            guard=lambda c: True,
            write=lambda c, v: commit.Change(v, (OUTPUT, OUTPUT)),
        )
    assert book.lookup("review", bad) is None
    for sql in (
        "UPDATE successors SET task_id=7",
        "DELETE FROM successors",
        "INSERT OR REPLACE INTO successors SELECT book_id,receipt_id,position,task_id+9 FROM successors",
        "INSERT INTO successors SELECT book_id,receipt_id,8,12 FROM successors LIMIT 1",
        "UPDATE outbox SET ref='p2'",
        "DELETE FROM outbox",
        "INSERT OR REPLACE INTO outbox SELECT * FROM outbox",
        "UPDATE receipts SET input_sha256=lower(hex(randomblob(32)))",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            book.db.write(lambda c, sql=sql: c.execute(sql).rowcount)
    assert book.lookup("accept", ACCEPT) == first
    assert commit.pending(book.db)[0].ref == "p1"


def test_case_U05_racing_consumers_recover_same_effect(book, first):
    from threading import Barrier, Lock

    wait = Barrier(2)
    mutex = Lock()
    writes = {}

    class Index:
        def lookup(self, job):
            wait.wait(timeout=5)

        def apply_once(self, job):
            with mutex:
                if job.id not in writes:
                    writes[job.id] = job.ref
                return writes[job.id]

    (job,) = commit.pending(book.db)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: commit.deliver(book.db, job.id, Index()), range(2)))
    assert results == ["p1", "p1"] and writes == {job.id: "p1"}
    assert not commit.pending(book.db)
    with pytest.raises(sqlite3.IntegrityError):
        book.db.write(lambda c: c.execute("UPDATE outbox SET ack=NULL").rowcount)
