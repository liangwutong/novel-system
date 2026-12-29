"""J04. Use the actual planning, comparison and reissue gates for a W03 handoff."""

from functools import partial

import pytest

from novel.planning import chapter
from tests import test_draft as draft
from tests import test_planning_chapter as drafting
from tests import test_release as public
from tests.test_planning_chapter import prepared as prepared
from tests.test_preflight_ordinary import assigned as assigned
from tests.test_preflight_ordinary import base as base
from tests.test_preflight_ordinary import comparison_for as comparison_for
from tests.test_preflight_ordinary import fixture as fixture
from tests.test_preflight_ordinary import library as library
from tests.test_preflight_ordinary import opened as opened
from tests.test_preflight_ordinary import planned as planned
from tests.test_preflight_ordinary import ready as ready
from tests.test_preflight_ordinary import released as released
from tests.test_preflight_ordinary import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


def planner(run, opened):
    return chapter.ChapterPlan(run.gateway, run.store, drafting.ROLES, comparison=opened[2])


def test_case_J04_recover_before_adoption_then_send_a_new_assignment(assigned, planned, opened):
    from novel.writing.resolution import history, planning
    from tests.test_writing_resolution import DIRECT, LINE, count, pick, reviewed

    _, case, s, prior = assigned
    unit, run, script, _ = pick(assigned, "提请规划")
    assert unit.run().status == "P07"
    work = unit.work
    root = planning.open_plan(work, planner(run, opened))
    assert root != prior.position.task and root == planning.open_plan(work, planner(run, opened))
    db = case[1].db
    assert db.read(
        lambda c: c.execute(
            "SELECT revoked FROM send_reviews WHERE target_task=?", (work.req.payload["writer"],)
        ).fetchone()[0]
    )
    proposal = drafting.proposal(planned[1])
    proposal["当章作用"] = "沈禾查验名册，查清1号船，再目送渡船。"
    script.expect("P07", "main", proposal, "查验名册", "查清1号船")
    worker = planner(run, opened)
    (n,) = worker.schedule()
    worker.execute(n)
    script.expect("P02", "chapter", drafting.report(proposal), "查验名册")
    receipt = planning.replan(work, planner(run, opened))
    assert receipt == planning.replan(work, planner(run, opened))
    new = receipt.actual
    assert new.plan == s.plan + 1 and new.last_chapter == s.last_chapter
    plan = db.read(lambda c: chapter.results(c, new))
    assert plan.position.task == root and plan.task != prior.task
    assert plan.proposal.当章作用 == proposal["当章作用"]
    script.expect("P08", "main", draft.TASK)
    script.expect("W01", "main", public.PASS)
    factory = partial(type(run), history=history(work))
    active = factory(run.gateway, run.store, run.receivers, new)
    active.execute()
    active.execute()
    assert not script.queue and len(script.calls) == 6
    again = (factory, case, new, plan)
    draft.write(again, LINE)
    reviewed(again)
    assert sorted(count(active)) == sorted([*DIRECT, "P07", "P02", "P08", "W01"])


def test_case_J04_expired_setting_authority_cannot_dispatch(assigned, opened):
    from novel.writing.resolution import planning
    from tests.test_writing_resolution import pick

    unit, run, script, grant = pick(assigned, "退回任务")
    assert unit.run().status == "P07"
    grant[0] = None
    with pytest.raises(ValueError):
        planning.open_plan(unit.work, planner(run, opened))
    assert not unit.work.db.read(lambda c: c.execute("SELECT 1 FROM chapter_boundaries").fetchone())
    assert len(script.calls) == 2


@pytest.fixture
def approved(released, prepared):
    from novel.writing.release import Release
    from tests import test_terminal_flow as terminal

    case = prepared[1]
    assert terminal.named(case, prepared[4]).kind == "volume"
    data = drafting.proposal(prepared)
    question = drafting.question("怎样描写查验名册时的动作？")
    data["场次与候选材料编号"][0]["执笔待决项"] = [question]
    drafting.send(prepared, "P07", data)
    worker = drafting.send(prepared, "P02", drafting.report(data, ("可选",)))
    snap = worker.adopt().actual
    return Release, case, snap, case[1].db.read(lambda c: chapter.results(c, snap))


def test_case_J04_pending_can_be_projected_only_onto_the_decision_path(approved, library):
    from novel.writing import questions as q
    from novel.writing.dispatch import Dispatch, Grant
    from novel.writing.resolution import Resolution
    from tests.integration.learning.replay import Script
    from tests.test_gateway_approval import claim
    from tests.test_writing_resolution import LINE, preflight, reviewed

    api, case, snap, plan = approved
    cfg, service, store, _ = case
    script = Script(cfg, service)
    bare = api(script.gateway(), store, public.ROLES, snap)
    with pytest.raises(ValueError):
        bare.enable_questions()
    run = api(script.gateway(), store, public.ROLES, snap, allow_questions=True)
    (qid,) = run.enable_questions()
    assert run.enable_questions() == (qid,)
    assert all(plan.questions[0].question not in x.text for x in run.job().blocks)
    script.expect(
        "P08",
        "main",
        dict(
            给主笔的任务="从沈禾持有原账册写起，让他在许川面前查验名册，查清1号船，写到目送渡船。"
        ),
    )
    run.execute()
    with pytest.raises(ValueError, match="question_path_required"):
        run.execute()
    request = run.job()
    lease = claim(run.gateway, request.request.task_id)
    signal = q.Signal(
        qid,
        1,
        "写法选择",
        "原账册",
        "查验名册",
        "查清1号船",
        (1,),
        q.Access("沈禾", ("请求范例",), "核1"),
        binding="A1",
    )
    facts = q.Inputs((1,), 1, "已核", "无须学习", (signal,), examples=1)
    batch = q.freeze(run.gateway, request, lease, facts)
    assert batch.items[0].question_id == qid
    script.expect(
        "W01", "combined", dict(条目=[dict(范围=f"件{i}", 决定="可发送") for i in (1, 2)])
    )
    batch.prepare(run.gateway, request).submit(run.gateway, lease)
    with pytest.raises(ValueError):
        run.draft()
    with pytest.raises(ValueError):
        bare.draft()
    assert len(script.calls) == 2
    script.expect("W03", "main", dict(决定="可以执笔"))
    work = Dispatch(run.gateway, batch, lambda c: Grant("2" * 64))
    work.submit(claim(run.gateway, batch.decision.request.task_id))
    run.resolution = unit = Resolution(work, request)
    assert unit.run().status == "W04"
    active = (partial(api, resolution=unit), case, snap, plan)
    draft.write(active, LINE)
    result = reviewed(active)
    preflight(approved, library, unit, run, result)
