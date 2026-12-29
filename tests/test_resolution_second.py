"""J04. One book, one real locked chapter, all eleven calls for its successor."""

from collections import Counter
from functools import partial

import pytest

from novel.memory import search
from novel.memory.inquiry import Inquiry
from novel.planning import chapter
from novel.writing import questions as q
from novel.writing.dispatch import Dispatch, Grant
from novel.writing.release import Release
from novel.writing.resolution import Resolution, history
from tests import test_draft as draft
from tests import test_planning_chapter as drafting
from tests import test_planning_volume as volume
from tests import test_release as public
from tests.continuation_fixtures import line
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.integration.learning.replay import Script
from tests.test_continue_evidence import checked
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import next_plan as next_plan
from tests.test_decision import recall
from tests.test_gateway_approval import claim
from tests.test_memory_inquiry import WHO, batch, more, ok
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source
from tests.test_writing_dispatch import states
from tests.test_writing_resolution import DIRECT

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def replies(service):
    return service.db.read(
        lambda c: Counter(
            tuple(r)
            for r in c.execute(
                """SELECT json_extract(metadata,'$.key.card'),status FROM dispatch_replies
        WHERE book_id=?""",
                (service.book,),
            )
        )
    )


def test_case_J04_eleven_calls_from_second_P07_through_V02(next_plan, opened, library):
    _, (_, case, _, _), comparison, _ = opened
    cfg, service, store, _ = case
    before = replies(service)
    script = Script(cfg, service)
    gateway = script.gateway()
    worker = chapter.ChapterPlan(gateway, store, drafting.ROLES, comparison=comparison)
    inputs = worker._inputs()
    assert inputs.position.chapter == 2 and inputs.start == (("Z1", "查清1号船"),)
    data = drafting.proposal((volume.draft(opened, 3, prep=True),))
    data["起点原句"] = [dict(材料号="Z1", 原句="查清1号船")]
    data["当章作用"] = "查验第2条记录。"
    data["必要结果及依据"] = [dict(inputs.position.actions[0].model_dump(), 依据=["A1", "M1"])]
    data["场次与候选材料编号"][0]["候选材料号"].append("Z1")
    report = drafting.report(data)
    report["处理范围"]["适用范围"] = "第2章"
    item = volume.parent.review()["核对项"][0]
    item.update(计划落点="查验2", 理由="在交账前查验名册，尚未递账册。")
    report["核对项"].insert(0, item)
    script.expect("P07", "main", data, "查清1号船")
    script.expect("P02", "chapter", report, "查清1号船")
    for _ in range(2):
        (n,) = worker.schedule()
        worker.execute(n)
    snap = worker.adopt().actual
    plan = service.db.read(lambda c: chapter.results(c, snap))
    assert snap.last_chapter == 1 and plan.start_receipt == inputs.position.start_receipt
    run = Release(gateway, store, public.ROLES, snap)
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从查清1号船接上，让沈禾拿原账册当着许川查验名册，查清2号船，写到目送渡船。"
        ),
    )
    run.execute()
    review = run.job()
    lease = claim(gateway, review.request.task_id)
    signal = q.Signal(
        q.Event("前场变化", 1, 1, 1),
        1,
        "前情疑点",
        "沈禾",
        "原账册",
        "查清2号船",
        (1,),
        q.Access("沈禾", ("补查前情",), "首章可见段"),
    )
    slate = q.freeze(
        gateway, review, lease, q.Inputs((1,), 1, "已核", "无须学习", (signal,), reads=1)
    )
    script.expect(
        "W01", "combined", dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    )
    slate.prepare(gateway, review).submit(gateway, lease)
    script.expect("W03", "main", recall(slate.items[0]))
    work = Dispatch(gateway, slate, lambda c: Grant("2" * 64))
    work.submit(claim(gateway, slate.decision.request.task_id))
    op = work.current().task
    visible = line(1).split("，便站在")[0]

    def scope(c, row):
        assert row["acceptance"] == "W03" and row["task_id"] == op
        return search.View(
            snap,
            op,
            "W03",
            1,
            1,
            day=0,
            address="沈禾",
            allowed=(search.Visible((1, 1), 0, 0, 0, len(visible)),),
        )

    source = search.Search(service.db, store, scope)
    try:
        unit = Resolution(work, review, inquiry=Inquiry(gateway, source, WHO))
        active = partial(Release, resolution=unit, history=history(work))
        current = active(gateway, store, public.ROLES, snap)
        request = more(1, "原账册")
        request["请求"].update(
            对象="沈禾", 问题="查验了哪一本？", 用途="交接查验", 已有线索="查清1号船"
        )
        script.expect("W02", "main", batch(request, action="查本书"), "原账册")
        fact = ok(1, 1, 1, visible)
        fact.update(已证内容="沈禾翻开原账册", 支持范围="仅能证明查验时所用的账册")
        script.expect("W02", "review", batch(fact), visible)
        script.expect("W01", "main", public.PASS, visible)
        outcome = unit.run(current)
        assert outcome.status == "W04" and states(work)[outcome.question] == "已解决"
        assert not script.queue and len(script.calls) == 8
        packet = current.draft()
        assert packet.fingerprint != slate.writer_packet
        with pytest.raises(PermissionError):
            gateway.approval.require(*review.review_items[0])
        extra = packet.job.blocks[-1]
        assert (
            extra.slot == "本书原段" and extra.text == visible and extra.source.source.local_id == 1
        )
        assert "便站在渡口" not in gateway.prepare_target(packet.job).compiled.user
        active_book = active, case, snap, plan
        draft.write(active_book, line(2))
        verdict, _, comparison = checked(active_book, library)
        assert verdict.passed and comparison.candidate.text == line(2)
        actual = replies(service) - before
        assert actual == Counter((card, "accepted") for card in [*DIRECT, "W02", "W02", "W01"])
        assert actual.total() == 11
    finally:
        source.close()
