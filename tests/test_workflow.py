"""A real book, short graph transactions, and no external worker."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database
from novel.workflow import graph as g

pytestmark = pytest.mark.offline
B = "潮汐"
R = "run"
NOW = datetime(2026, 12, 15, tzinfo=UTC)
ORIGIN = Versions(B, "origin", 0, 0, 0, 0, 0, 0, 0)
REQ = Request(B, R, 1, "accept", ORIGIN, {})
OUT = (RecordRef(B, "file", 1, 1),)


@pytest.fixture
def db(tmp_path):
    rt = build_runtime(load_config())
    with Database(tmp_path / "story.db", subject=rt.scope.subject, book_id=B) as db:

        def accept(c, v):
            g.create(c, B, R, "origin")
            return Change(v, OUT)

        Committer(db, rt).accept(REQ, reserved_book=B, write=accept)
        yield db


def task(i, kind="check", **kwargs):
    return g.Task(i, kind, "origin", f"证据{i}", "引句核回", **kwargs)


def add(db, tasks, edges=()):
    db.write(lambda c: g.add(c, B, R, tasks, edges))


def status(db, now=NOW):
    return db.write(lambda c: g.inspect(c, B, R, now))


def start(db, i, at=NOW):
    db.write(lambda c: g.claim(c, B, i, at))


def state(db, i):
    return db.read(lambda c: dict(g.current(c, B, i)))


def test_case_U06_cycle_and_bad_input_leave_no_partial_graph(db):
    add(db, (task(1), task(2)), (g.Edge(2, 1),))
    assert status(db).ready == (1,) and status(db).missing == {2: (1,)}
    for edges in [(g.Edge(1, 3), g.Edge(3, 2)), (g.Edge(3, 2, revision=8),), (g.Edge(3, 3),)]:
        with pytest.raises(g.GraphError):
            add(db, (task(3),), edges)
        assert status(db).missing == {2: (1,)}
        assert db.read(lambda c: c.execute("SELECT count(*) FROM tasks").fetchone()[0]) == 2


def test_case_U06_single_chapter_and_four_workers(db):
    add(db, (task(1, "write", chapter=1), *(task(i) for i in range(2, 6))))
    for i in range(1, 5):
        start(db, i)
    with pytest.raises(g.GraphError):
        start(db, 5)
    with pytest.raises(g.GraphError):
        add(db, (task(6, "write", chapter=2),))
    with pytest.raises(g.GraphError):
        add(db, (task(6, "write", chapter=1),))
    db.write(lambda c: g.report(c, B, 1, "draft"))
    assert state(db, 1)["state"] == "review"
    start(db, 5)
    with pytest.raises(g.GraphError):
        add(db, (task(6, "write", chapter=1),))
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.approve(c, B, 2))
    assert state(db, 2)["state"] == "running"


def test_case_U06_limited_specialty_tree(db):
    add(db, (task(1, "plan"), task(2, "idea")))
    start(db, 1)
    add(db, (task(3, "specialty", parent=1),))
    start(db, 3)
    add(db, (task(4, "specialty", parent=3),))
    start(db, 4)
    with pytest.raises(g.GraphError):
        add(db, (task(5, "specialty", parent=4),))
    db.write(lambda c: g.report(c, B, 4, "ref"))
    db.write(lambda c: g.correct(c, B, 4, "缺项"))
    start(db, 4)
    db.write(lambda c: g.report(c, B, 4, "ref2"))
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.correct(c, B, 4, "缺项"))
    db.write(lambda c: g.approve(c, B, 4))
    start(db, 3)
    add(db, tuple(task(i, "specialty", parent=3) for i in range(5, 9)))
    for i in range(5, 9):
        start(db, i)
        db.write(lambda c, i=i: g.report(c, B, i, "ok"))
        db.write(lambda c, i=i: g.approve(c, B, i))
    start(db, 3)
    with pytest.raises(g.GraphError):
        add(db, (task(9, "specialty", parent=3),))
    assert state(db, 3)["state"] == "running"
    start(db, 2)
    with pytest.raises(g.GraphError):
        add(db, (task(9, "specialty", parent=2),))
    with pytest.raises(g.GraphError):
        add(db, (task(9, parent=2),))


def test_case_U06_wait_retry_block(db):
    add(db, (task(1), task(2)), (g.Edge(2, 1),))
    start(db, 1)
    db.write(lambda c: g.wait(c, B, 1, "等待核权", "许可到账"))
    assert status(db).ready == ()
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.resume(c, B, 1, "其他事件"))
    db.write(lambda c: g.resume(c, B, 1, "许可到账"))
    start(db, 1)
    until = NOW + timedelta(seconds=3)
    db.write(lambda c: g.retry(c, B, 1, "临时超时", until))
    assert not status(db, until - timedelta(microseconds=1)).ready
    assert status(db, until).ready == (1,)
    start(db, 1, until)
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.skip(c, B, 1, "empty"))
    db.write(lambda c: g.block(c, B, 1, "证据缺失", "取得许可"))
    assert status(db).stops[1] == ("证据缺失", "取得许可")
    assert status(db).missing == {2: (1,)}
    db.write(lambda c: g.resume(c, B, 1, "取得许可"))
    assert status(db).ready == (1,)


def test_case_U06_revalidate_only_real_dependencies(db):
    add(
        db,
        (
            task(1, depends=("memory",)),
            task(2, depends=("plan",)),
            task(3, depends=("plan",)),
            task(4, depends=("memory",)),
            task(5, depends=("memory",)),
        ),
        (g.Edge(2, 1),),
    )
    for i in (1, 4, 5):
        start(db, i)
        db.write(lambda c, i=i: g.report(c, B, i, "ok"))
        db.write(lambda c, i=i: g.approve(c, B, i))
    db.write(lambda c: g.seal(c, B, (4,)))
    new = replace(ORIGIN, snapshot_id="s2", memory=1)
    svc = Committer(db, build_runtime(load_config()))
    svc.apply("memory", REQ, guard=lambda c: True, write=lambda c, v: Change(new, OUT))
    examined = []

    def still_true(row, changed):
        examined.append((row["task_id"], changed))
        return row["task_id"] == 5

    invalid = db.write(lambda c: g.refresh(c, B, new, still_true))
    assert set(invalid) == {1, 2}
    assert state(db, 1)["state"] == state(db, 2)["state"] == "stale"
    assert 3 in status(db).ready and state(db, 4)["state"] == "done"
    assert state(db, 5)["basis"] == "s2" and state(db, 5)["snapshot_id"] == "origin"
    assert {i for i, _ in examined} == {1, 5}
    with pytest.raises(g.GraphError):
        start(db, 2)


def test_case_U06_skip_cannot_erase_blocked_review(db):
    add(db, (task(1, optional=True), task(2, optional=True)))
    start(db, 1)
    db.write(lambda c: g.report(c, B, 1, "proof"))
    db.write(lambda c: g.block(c, B, 1, "缺原句", "原句到达"))
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.skip(c, B, 1, "limit"))
    db.write(lambda c: g.resume(c, B, 1, "原句到达"))
    assert state(db, 1)["state"] == "review" and state(db, 1)["result_ref"] == "proof"
    db.write(lambda c: g.skip(c, B, 2, "empty"))
    assert state(db, 2)["outcome"] == "empty" and not state(db, 2)["result_ref"]


def test_case_U06_before_explicit_refresh_cannot_claim_or_accept_stale(db):
    add(
        db,
        (task(1), task(2), task(3), task(4, depends=("plan",)), task(5, depends=("plan",))),
        (g.Edge(4, 1),),
    )
    for i in (1, 2, 3):
        start(db, i)
    for i in (1, 3):
        db.write(lambda c, i=i: g.report(c, B, i, "ready"))
    db.write(lambda c: g.approve(c, B, 1))
    new = replace(ORIGIN, snapshot_id="new", memory=1)
    Committer(db, build_runtime(load_config())).apply(
        "memory", REQ, guard=lambda c: True, write=lambda c, v: Change(new, OUT)
    )
    assert status(db).ready == (5,)
    with pytest.raises(g.GraphError):
        start(db, 4)
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.report(c, B, 2, "late"))
    with pytest.raises(g.GraphError):
        db.write(lambda c: g.approve(c, B, 3))
    start(db, 5)
