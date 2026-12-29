"""N01. Restore the actual sending scope for each reviewed stretch."""

import json

import pytest

from novel.memory import transfer
from novel.planning import chapter
from novel.verify import review
from novel.writing.scenes import Scenes
from tests import test_planning_chapter as planning
from tests import test_planning_volume as volume
from tests import test_release as public
from tests import test_review_flow as flow
from tests.test_candidate_extract import WHO, answer
from tests.test_continue_runner import Stream
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import end as end
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import one, run
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source
from tests.test_scene_chain import two as two
from tests.test_transfer import action

pytestmark = pytest.mark.offline


def merged(stages):
    from novel.verify.coverage import Merge

    draft = stages.assemble().candidate
    job = Merge(stages.gateway, stages.store, WHO, stages.snapshot, draft.parent)
    assert not job.schedule()
    return job.result()


def test_case_N01_switch_keeps_task_seams_and_hearers_out_of_first_reading(two):
    options = dict(moments=(1, 2))
    one(two, 1, **options)
    one(two, 2, **options)
    aggregate = merged(run(two, **options))
    audit = flow.audit(two)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    assert packet.mode == "independent" and packet.moment == 2
    assert [b.moment for b in packet.blocks if b.slot == "原文" and b.scope == "draft"] == [
        1,
        1,
        1,
        2,
    ]
    heads = json.loads(next(b.text for b in packet.blocks if b.slot == "视角"))["分场"]
    assert [(r["起段"], r["止段"], r["视角"], r["时点"]) for r in heads] == [
        (1, 3, "全知", 1),
        (4, 4, "沈禾", 2),
    ]
    independent = audit.gateway.prepare(audit.job(1)).compiled.user
    assert "今夜不走" in independent and "实发任务" not in independent
    assert all(t not in independent for t in ("船主等着结账", "渡口私语", "许川持有原账册"))
    flow.send(two, 1, "independent")
    assert audit.schedule() == (2,)
    check = audit.packet(2)

    def items(kind):
        return [
            (i.coverage, json.loads(check.basis[i.basis[0]]))
            for i in check.issues
            if i.kind == kind
        ]

    (first, left), (second, right) = items("边界")
    assert first == (1, 2, 3) and second == (4,)
    assert "渡口私语" in left["实发任务"] and "追问开船" in right["实发任务"]
    assert "许川持有原账册" in str(right["实发前态"]) and "今夜不走" not in str(right["实发前态"])
    people = {info["原称"]: info["线索"] for _, info in items("出入") if "原称" in info}
    assert any(row["变化"] == 3 and "听者" in row["角色"] for row in people["船夫"])
    assert all(row["变化"] != 3 for row in people["沈禾"])
    assert any(row["变化"] == 1 and "接收方" in row["角色"] for row in people["许川"])
    flow.send(two, 2, "compare")
    assert not audit.schedule()
    assert audit.result().passed and audit.result().aggregate == aggregate
    # Even a well-formed assignment from the same book and chapter is not interchangeable.
    audit.db.write(
        lambda c: (
            c.execute(
                """UPDATE release_steps SET response=(SELECT response FROM release_steps WHERE scene=1)
          WHERE scene=2"""
            ).rowcount
        )
    )
    with pytest.raises(ValueError, match="missing_assignment"):
        audit.result()


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N01_ordinary_two_groups_eleven_accepted_calls_no_repeat(released, opened):
    _, (_, case, _, _), comparison, _ = opened
    data = volume.draft(opened, 3, prep=True)
    volume.send(opened, "P03", data)
    volume.send(opened, "P02", volume.review(data)).adopt()
    cfg, svc, store, _ = case
    tape = Stream(cfg, svc)
    tape.store = store
    proposal = planning.proposal((data,))
    first = proposal["场次与候选材料编号"][0]
    first["视角"] = "全知"
    proposal["场次与候选材料编号"].append(
        dict(first, 视角="实体1", 候选材料号=["M1"], 停点="移开目光")
    )
    tape.expect("P07", "main", proposal)
    tape.expect("P02", "chapter", planning.report(proposal))
    planner = chapter.ChapterPlan(tape.gateway(), store, planning.ROLES, comparison=comparison)
    while pending := planner.schedule():
        planner.execute(*pending)
    s = planner.adopt().actual
    plan = svc.db.read(lambda c: chapter.results(c, s))
    assert not plan.permit
    left = "沈禾持着原账册，当许川的面查验名册，查清1号船，说罢目送渡船。"
    right = "沈禾移开目光，走进了渡口的小茶铺。"
    for moment, task, line, fact in (
        (
            1,
            "从沈禾持有原账册。接着写，跟随全知。写沈禾在许川面前查验名册，查清1号船，写到目送渡船。",
            left,
            action(left, "沈禾", "原账册", "查验", "已查清", "查清1号船"),
        ),
        (
            2,
            "从沈禾此刻可见的现场接起。跟随沈禾，写到移开目光。",
            right,
            action(right, "沈禾", "位置", "入场", "已抵达", "走进了渡口的小茶铺"),
        ),
    ):
        tape.expect("P08", "main", dict(给主笔的任务=task))
        tape.expect("W01", "main", public.PASS)
        tape.expect("W04", "main", line)
        tape.expect("V01", "scene", answer(dict(fact, 时点=f"第{moment}日")))
    stages = Scenes(tape.gateway(), store, dict(public.ROLES, V01=WHO), s, moments=(1, 2))
    stages.run()
    agg = merged(stages)
    state = svc.db.read(lambda c: transfer.trial(c, store, s, plan, agg))
    assert not state.unresolved and len(state.events) == 2
    tape.expect("V02", "compare", "ok", "移开目光", "查验名册")
    audit = review.Audit(tape.gateway(), store, flow.WHO, s, plan.task)
    assert audit.schedule() == (1,)
    audit.execute(1)
    assert not audit.schedule() and audit.result().passed
    assert not tape.queue
    assert [key[0] for key, _, _ in tape.calls] == [
        "P07",
        "P02",
        *(["P08", "W01", "W04", "V01"] * 2),
        "V02",
    ]
