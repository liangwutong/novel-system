"""A completed P08 root cannot read openings through either ordinary scene interface."""

from dataclasses import replace

import pytest

from novel.memory.opening import Opening, Scene, writer
from novel.memory.opening.query import notice
from novel.workflow import graph
from tests.test_commission_resolve import person
from tests.test_opening_memory import commission, item
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline


def test_case_D06_finished_prepare_is_not_a_live_disclosure(request, monkeypatch):
    records = [
        item(1, 1, "沈禾守住渡口。", "沈禾", "守住", "渡口", public="开篇", day="开篇前"),
        item(2, 1, "原账册为原件。", "原账册", "为", "原件", public="第1章", day="开篇前"),
        item(1, 2, "沈禾须亲手将原账册交给许川。", "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    people = [
        person(1, "沈禾"),
        person(2, "原账册", "原件", "物件"),
        person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, people, "保持不同")
    receipt = Opening(svc, store).publish()
    snap = receipt.actual
    task = receipt.successors[0] + 1
    scene = Scene(task, (1,), listener="许川")
    new = replace(scene, records=(2,))

    def close(c):
        graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(task, "prepare", snap.snapshot_id, "渡口", "P08", chapter=1),),
        )
        graph.claim(c, svc.book, task, svc.runtime.clock.utc_now())
        assert writer(c, snap, scene) and notice(c, snap, new)
        graph.report(c, svc.book, task, "收妥")
        graph.approve(c, svc.book, task)
        assert not writer(c, snap, scene) and not notice(c, snap, new)

    svc.db.write(close)
