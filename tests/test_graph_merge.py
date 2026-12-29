"""Two checks share a SQLite writer. A consumed empty answer stays final."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.storage.commit import Change, Committer
from novel.storage.sqlite import Database

pytestmark = pytest.mark.offline


def test_case_U06_parallel_checks_release_and_merge_once(tmp_path):
    from novel.workflow import graph

    book, run = "渡口", "查证批次"
    now = datetime(2026, 12, 15, tzinfo=UTC)
    origin = Versions(book, "origin", 0, 0, 0, 0, 0, 0, 0)
    request = Request(book, run, 10, "submission", origin, {})
    runtime = build_runtime(load_config(environ={}))

    def accept(c, current):
        graph.create(c, book, run, "origin")
        graph.add(c, book, run, (graph.Task(1, "plan", "origin", "全书", "核查"),))
        return Change(current, (RecordRef(book, "run", 1, 1),), successors=(1,))

    with Database(tmp_path / "book.db", subject=runtime.scope.subject, book_id=book) as db:
        Committer(db, runtime).accept(request, reserved_book=book, write=accept)

        def call(method, *args):
            return db.write(lambda c: method(c, book, *args))

        def task(number):
            return call(graph.current, number)

        def consumed():
            return db.write(
                lambda c: dict(
                    c.execute(
                        "SELECT prerequisite, consumed FROM dependencies WHERE book_id=? AND task_id=1",
                        (book,),
                    )
                )
            )

        def claim(number):
            try:
                call(graph.claim, number, now)
            except graph.GraphError:
                return False
            return True

        assert claim(1)
        children = (
            graph.Task(2, "check", "origin", "查证甲", "核查", parent=1),
            graph.Task(3, "check", "origin", "查证乙", "核查", parent=1, optional=True),
        )
        call(graph.add, run, children)
        assert task(1)["state"] == "waiting"
        assert sorted(call(graph.inspect, run, now).ready) == [2, 3]

        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(claim, (2, 3))) == [True, True]
            assert task(2)["state"] == task(3)["state"] == "running"
            call(graph.report, 2, "refA")
            assert task(2)["state"] == "review"
            call(graph.approve, 2)
            assert not call(graph.inspect, run, now).ready and not claim(1)
            call(graph.skip, 3, "limit")
            assert call(graph.inspect, run, now).ready == (1,)
            assert sum(pool.map(claim, (1, 1))) == 1

        assert consumed() == {2: "value", 3: "limit"}
        assert task(3)["result_ref"] is None
        with pytest.raises(graph.GraphError):
            call(graph.report, 3, "lateRefB")
        assert consumed() == {2: "value", 3: "limit"}
        assert task(3)["result_ref"] is None and task(3)["outcome"] == "limit"
        assert task(1)["state"] == "running"
        assert not call(graph.inspect, run, now).ready
        call(graph.report, 1, "merged")
        call(graph.approve, 1)
        assert task(1)["state"] == "done" and not claim(1)
