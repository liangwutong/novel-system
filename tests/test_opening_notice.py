"""D06. Never lift the historical writer cutoff to disclose a new scene-bound message."""

from dataclasses import replace

import pytest

from novel.memory.opening import Opening, Scene, writer
from novel.workflow import graph
from tests.test_commission_resolve import person
from tests.test_opening_memory import commission, item
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline


def test_case_D06_notice_is_single_current_and_bound_to_listener(request, monkeypatch):
    from novel.memory.opening.query import notice

    records = [
        item(1, 1, "沈禾看守渡口。", "沈禾", "看守", "渡口", public="第1章", day="第2日"),
        item(2, 1, "原账册为原件。", "原账册", "为", "原件", public="第2章", day="开篇前"),
        item(1, 2, "沈禾须亲手将原账册交给许川。", "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    profiles = [
        person(1, "沈禾") | {"听者": "许川", "场合": "渡口", "任期": "上任后"},
        person(2, "原账册", "原件", "物件"),
        person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, profiles, "保持不同")
    receipt = Opening(svc, store).publish()
    s = receipt.actual
    task = receipt.successors[0] + 1
    svc.db.write(
        lambda c: graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(task, "prepare", s.snapshot_id, "渡口", "P08", chapter=1),),
        )
    )
    scene = Scene(task, (1,), day=2, listener="许川", occasion="渡口", term="上任后")
    assert not svc.db.read(lambda c: writer(c, s, scene))
    result = svc.db.read(lambda c: notice(c, s, scene))
    assert [x.text for x in result] == ["沈禾看守渡口。"]
    for wrong in (
        dict(records=(1, 2)),
        dict(records=(2,)),
        dict(listener="旁人"),
        dict(listener="未说明"),
        dict(occasion="家里"),
        dict(term="到任前"),
        dict(day=1),
        dict(cutoff=1),
    ):
        assert not svc.db.read(lambda c, wrong=wrong: notice(c, s, replace(scene, **wrong)))
