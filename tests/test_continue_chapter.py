"""E14. Actual locked evidence, P07, independent P02, release and W04. No synthetic head."""

import pytest

from novel.commit.publish import Publisher
from novel.planning import chapter
from tests import test_draft as draft
from tests import test_planning_chapter as drafting
from tests import test_planning_volume as volume
from tests import test_release as public
from tests.continuation_fixtures import line as line
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.integration.learning.replay import Script
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import next_plan as next_plan
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_E14_same_actor_requires_a_witnessed_exact_phrase(ordinary_first):
    from novel.planning.chapter.continuation import read

    gate, request = ordinary_first
    lock = Publisher(gate).submit(request)
    cue = gate.db.read(lambda c: read(c, gate.store, lock.actual, lock.receipt_id))
    assert cue.viewpoint == "实体1" and cue.pin.quote == "查清1号船"
    assert cue.pin.source.local_id == 1 and cue.pin.spans[0].start == line(1).index("查清")
    with pytest.raises(ValueError):
        gate.db.read(lambda c: read(c, gate.store, lock.actual, "0"))


def test_case_E14_unwitnessed_result_cannot_supply_an_opening(ordinary_case):
    from novel.planning.chapter.continuation import read

    gate, request = ordinary_case
    lock = Publisher(gate).submit(request)
    cue = gate.db.read(lambda c: read(c, gate.store, lock.actual, lock.receipt_id))
    assert not cue.direct and not cue.spellings and not cue.users
    assert cue.witness is None and cue.event_id is None


def write_next(opened, *, shift=None):
    from novel.writing.release import Release

    _, (_, case, _, _), comparison, _ = opened
    cfg, service, store, _ = case
    script = Script(cfg, service)
    gateway = script.gateway()
    worker = chapter.ChapterPlan(gateway, store, drafting.ROLES, comparison=comparison)
    inputs = worker._inputs()
    chapter_no = inputs.position.chapter
    origin = f"查清{chapter_no - 1}号船"
    assert inputs.start == (("Z1", origin),)
    data = drafting.proposal((volume.draft(opened, 3, prep=True),))
    data["起点原句"] = [dict(材料号="Z1", 原句=origin)]
    data["当章作用"] = f"查验第{chapter_no}条记录。"
    data["必要结果及依据"] = [dict(inputs.position.actions[0].model_dump(), 依据=["A1", "M1"])]
    scene = data["场次与候选材料编号"][0]
    scene["候选材料号"].append("Z1")
    if shift:
        scene["停点"] = f"另起时段，{shift}"
    reply = drafting.report(data)
    reply["处理范围"]["适用范围"] = f"第{chapter_no}章"
    if inputs.position.preparations:
        item = volume.parent.review()["核对项"][0]
        item.update(计划落点=f"查验{chapter_no}", 理由="在交账前查验名册，尚未递账册。")
        reply["核对项"].insert(0, item)
    script.expect("P07", "main", data, "Z1", origin)
    script.expect("P02", "chapter", reply, "Z1", origin)
    for _ in range(2):
        (n,) = worker.schedule()
        worker.execute(n)
    snap = worker.adopt().actual
    plan = service.db.read(lambda c: chapter.results(c, snap))
    assert plan.chapter == chapter_no and plan.start_receipt == inputs.position.start_receipt
    assigned = Release, case, snap, plan
    run = Release(gateway, store, public.ROLES, snap)
    anchor = "从沈禾此刻可见的现场接起。" if shift else origin
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务=f"从{anchor}接上，让沈禾拿原账册当着许川查验名册，查清{chapter_no}号船，写到{scene['停点']}。"
        ),
        anchor,
    )
    script.expect("W01", "main", public.PASS)
    run.execute()
    run.execute()
    seam = run.draft().job.blocks[-1]
    assert seam.slot == "接缝" and seam.text == anchor
    assert not script.queue
    candidate = draft.write(assigned, line(chapter_no))
    if shift:
        from novel.verify.extract import materials

        assert service.db.read(lambda c: materials.seam(c, store, snap, plan, candidate)) is None
    return assigned


@pytest.fixture
def second_draft(next_plan, opened):
    return write_next(opened)


def test_case_E14_second_chapter_has_a_real_pinned_start(second_draft):
    _, _, snap, plan = second_draft
    assert snap.last_chapter == 1 and plan.chapter == 2 and plan.start == ("查清1号船",)
