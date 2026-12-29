from dataclasses import replace

import pytest

from novel.workflow import graph
from tests.test_memory_inquiry import BOOK
from tests.test_planning_split import case as case
from tests.test_planning_split import cfg as cfg
from tests.test_planning_split import design, issue, record
from tests.test_planning_split import source as source

pytestmark = pytest.mark.offline


def test_case_H01_only_registered_proof_inherits_exact_planning_view(case):
    s, replay, b, _ = case
    replay.frames = issue(design(1, op="查证"), design(2))
    n = s.run(11, "登记", b).nodes[0].task
    search = s.inquiry.search

    def read(c):
        parent = search.view(c, 11, waiting=True)
        assert search.view(c, n) == replace(parent, task=n)
        graph.claim(c, BOOK, 12, replay.runtime.clock.utc_now())
        graph.add(
            c,
            BOOK,
            "series",
            (graph.Task(74, "specialty", parent.snapshot.snapshot_id, "旁支", "W02", parent=12),),
        )
        assert search.view(c, 74) is None

    s.db.write(read)
    authority = search.authority
    search.authority = lambda c, r: (
        replace(authority(c, r), address="旁人") if r["task_id"] == n else authority(c, r)
    )
    assert s.db.read(lambda c: search.view(c, n)) is None


def test_case_U06_reopen_rejects_lost_consumer_and_keeps_unaffected_sibling(case):
    s, replay, b, _ = case
    replay.frames = issue(design(1), design(2, scope="码头"))
    plan = s.run(11, "合并", b)
    a, other = (i.task for i in plan.nodes)

    def approve(c, n):
        graph.claim(c, BOOK, n, replay.runtime.clock.utc_now())
        graph.report(c, BOOK, n, "已核")
        graph.approve(c, BOOK, n)

    s.db.write(lambda c: [approve(c, n) for n in (a, other, plan.merge)])
    with pytest.raises(graph.GraphError):
        s.db.write(lambda c: graph.reopen(c, BOOK, 11, (a,)))
    s.db.write(lambda c: graph.reopen(c, BOOK, 11, (a, plan.merge)))
    assert record(s, 11)["state"] == record(s, plan.merge)["state"] == "waiting"
    assert record(s, a)["result_ref"] is None and record(s, other)["result_ref"] == "已核"
    with pytest.raises(graph.GraphError):
        s.db.write(lambda c: graph.report(c, BOOK, a, "旧回复"))
    s.db.write(lambda c: approve(c, a))
    assert record(s, plan.merge)["state"] == "ready" and record(s, 11)["state"] == "waiting"
