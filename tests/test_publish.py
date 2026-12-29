"""E09. Real book database, approved manuscript and current execution authority."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from novel.core.material import Domain, Source
from novel.planning import ending
from novel.storage.commit import Conflict, pending
from novel.storage.sqlite import sources
from novel.verify import titles
from novel.workflow import graph
from tests.test_preflight import approved as approved
from tests.test_preflight import assigned as assigned
from tests.test_preflight import base as base
from tests.test_preflight import closing as closing
from tests.test_preflight import comparison_for as comparison_for
from tests.test_preflight import end as end
from tests.test_preflight import fixture as fixture
from tests.test_preflight import gate
from tests.test_preflight import library as library
from tests.test_preflight import opened as opened
from tests.test_preflight import passed as passed
from tests.test_preflight import planned as planned
from tests.test_preflight import ready as ready
from tests.test_preflight import released as released
from tests.test_preflight import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def terminal_case(approved, passed):
    run = gate(approved, passed)
    return run, run.prepare("定稿").request


def intact(run):
    def read(c):
        assert graph.head(c, run.book) == run.snapshot
        assert ending.active(c, run.snapshot, run.terminal.fence(c).permit)
        assert [x.kind for x in titles.directory(c, run.book)] == ["volume"]
        for table in ("chapters", "chapter_events", "chapter_locks", "chapter_event_spans"):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()
        assert not c.execute("SELECT 1 FROM sources WHERE domain='final'").fetchone()
        assert not c.execute("SELECT 1 FROM receipts WHERE operation='lock'").fetchone()

    run.db.read(read)


def test_case_E09_final_text_graph_receipt_and_retry(terminal_case, library):
    from novel.commit.publish import Publisher, evidence

    run, req = terminal_case
    publisher = Publisher(run)
    receipt = publisher.submit(req)
    assert receipt.actual.last_chapter == 1 and receipt.actual.memory == req.expected.memory + 1
    assert receipt.operation == "lock" and len(receipt.successors) == 1
    assert receipt.mapping and len(set(receipt.mapping)) == len(receipt.mapping)

    def read(c):
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert graph.head(c, run.book) == receipt.actual
        src = Source(Domain.FINAL, run.book, 1, 1)
        final = sources.load(c, run.store, src, final_evidence=True)
        assert run.store.read(final.text) == run.report.candidate.text.encode()
        assert [x.kind for x in titles.directory(c, run.book)] == ["volume", "chapter"]
        rows = evidence.read(c, final)
        assert rows and all(q.source == src for _, _, item in rows for q in item.citations)
        assert c.execute("SELECT state FROM terminal_permits").fetchone()[0] == "consumed"
        assert str(c.execute("SELECT receipt_id FROM chapters").fetchone()[0]) == receipt.receipt_id
        node = graph.current(c, run.book, receipt.successors[0])
        assert node["acceptance"] == "F05" and node["state"] == "ready" and graph.valid(c, node)
        assert not c.execute(
            "SELECT 1 FROM tasks WHERE kind='write' AND state NOT IN ('done','stale')"
        ).fetchone()

    run.db.read(read)
    with pytest.raises(sqlite3.IntegrityError, match="book_finished"):
        run.db.write(
            lambda c: graph.add(
                c,
                run.book,
                "planning",
                (
                    graph.Task(
                        receipt.successors[0] + 1,
                        "write",
                        receipt.actual.snapshot_id,
                        "越过终章",
                        "W04",
                        chapter=2,
                    ),
                ),
            )
        )
    library.outage = True
    assert Publisher(run).submit(run.restore("定稿")) == receipt
    assert [u.kind for u in pending(run.db) if u.receipt_id == receipt.receipt_id] == [
        "chapter_index"
    ]
    with pytest.raises(Conflict, match="changed_input"):
        publisher.submit(replace(req, payload=dict(req.payload, changes="b" * 64)))
    run.db.read(read)


def test_case_E09_rolls_back_after_source_and_after_changes(terminal_case, approved, monkeypatch):
    from novel.commit.publish import Publisher, duties, evidence

    run, req = terminal_case
    clock = approved[1][3]
    for module in (evidence, duties):

        def crash(c, *args, module=module):
            assert c.execute("SELECT 1 FROM sources WHERE domain='final'").fetchone()
            if module is duties:
                assert c.execute("SELECT 1 FROM chapter_events").fetchone()
            raise RuntimeError("mid_publish")

        with monkeypatch.context() as patch:
            patch.setattr(module, "write", crash)
            with pytest.raises(RuntimeError, match="mid_publish"):
                Publisher(run).submit(req)
        intact(run)
        clock.seconds += 91
    # Expiry between writing and the final lease check must roll everything back too.
    original = duties.write

    def expire(*args):
        original(*args)
        clock.seconds += 91

    with monkeypatch.context() as patch:
        patch.setattr(duties, "write", expire)
        with pytest.raises(Conflict, match="lost_execution"):
            Publisher(run).submit(req)
    intact(run)
    assert Publisher(run).submit(req).actual.last_chapter == 1


def test_case_E09_two_ready_intents_one_chapter(terminal_case, monkeypatch):
    from novel.commit.publish import Publisher

    run, first = terminal_case
    second = run.prepare("第二申请").request
    other = replace(first, payload=dict(first.payload, final=(1, 1, "0" * 64)))

    def conflicting_draft():
        # Both valid contenders are past admission and own a lease. A changed
        # manuscript for this slot still cannot enter the publication transaction.
        with pytest.raises(ValueError, match="changed_preflight"):
            Publisher(run).submit(other)
        intact(run)

    barrier = Barrier(2, action=conflicting_draft, timeout=30)
    submit = run.release.gateway.committer.lock

    def together(*args, **kwargs):
        barrier.wait()
        return submit(*args, **kwargs)

    monkeypatch.setattr(run.release.gateway.committer, "lock", together)

    def race(req):
        try:
            return Publisher(run).submit(req)
        except Conflict as error:
            assert str(error) == "stale_snapshot"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, [first, second]))
    assert sum(bool(r) for r in results) == 1
    assert run.db.read(lambda c: c.execute("SELECT count(*) FROM chapters").fetchone()[0]) == 1
    with pytest.raises(sqlite3.IntegrityError):
        run.db.write(lambda c: c.execute("DELETE FROM chapters").rowcount)


@pytest.mark.parametrize("when", ["confirm", "claim"])
def test_case_E09_identical_request_wins_between_lookup_and_claim(terminal_case, monkeypatch, when):
    from novel.commit.publish import Publisher

    run, req = terminal_case
    target = run if when == "confirm" else run.service
    original = getattr(target, when)
    first = []

    def finish_elsewhere(*args, **kwargs):
        monkeypatch.setattr(target, when, original)
        first.append(Publisher(run).submit(req))
        return original(*args, **kwargs)

    monkeypatch.setattr(target, when, finish_elsewhere)
    assert Publisher(run).submit(req) == first[0]
    assert (
        run.db.read(
            lambda c: c.execute("SELECT count(*) FROM receipts WHERE operation='lock'").fetchone()[
                0
            ]
        )
        == 1
    )
