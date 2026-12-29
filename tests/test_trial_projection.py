"""J07. Project the approved pair without creating a chapter plan or resolving questions."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.planning.trial import Trials
from novel.workflow import graph
from tests import test_trials as demo
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]


@pytest.fixture
def dual(released, opened, request):
    flow, tape, data = demo.opening(opened)
    trial = Trials(flow)
    layout = getattr(request, "param", None)
    if layout:
        proposal = demo.split(data)
        if layout == "unequal":
            second = proposal["两案可变处"][1]
            second["场次"][1]["业务项"]["候选材料号"].remove("M1")
            for ref in second["引用表"]:
                if ref["使用者"] == "s2" and ref["字段位置"] == "材料":
                    ref["新目标"].remove("M1")
        tape.expect("P07", "trial", proposal)
        right = trial.expand().branches[1].proposal.model_dump()
        result = demo.reply(data, right)
        second = right["必要结果及依据"][1]["行动"]
        checks = result["条目"][0]["核验结果"]["核对项"]
        checks.insert(1, dict(checks[0], 编号=2, 原句=second["描述"], 计划落点=second["简称"]))
    else:
        raw, right = demo.variants(data)
        tape.expect("P07", "trial", raw)
        result = demo.reply(data, right)
    tape.expect("P02", "pair", result)
    pair = trial.review()
    assert pair.status == "ready" and not tape.queue

    def register(c):
        first = c.execute("SELECT MAX(task_id)+1 FROM tasks").fetchone()[0]
        roots = (first, first + 1)
        graph.add(
            c,
            flow.b,
            "planning",
            tuple(
                graph.Task(t, "prepare", flow.snap.snapshot_id, "试写", "P08", chapter=1)
                for t in roots
            ),
        )
        for root, permit in zip(roots, pair.branches, strict=True):
            c.execute(
                "INSERT INTO trial_writes(book_id,parent,branch,root,approval,context) VALUES (?,?,?,?,?,?)",
                (*flow.key, permit.branch, root, permit.approval, "e" * 64),
            )
        return roots

    return flow, pair.branches, flow.db.write(register)


def view(flow, permit, root, task=None):
    from novel.writing.trials.projection import project

    return flow.db.read(
        lambda c: project(
            c, flow.plan.store, flow.snap, flow.inputs, permit, root, task or root, 0, {}
        )
    )


def test_case_J07_distinct_public_methods_no_adoption_or_implicit_resolution(dual):
    from novel.writing.release.projection import project

    f, (a, b), (x, y) = dual
    plan, first = view(f, a, x)
    other, second = view(f, b, y)
    assert plan.task == x and other.task == y
    assert plan.receipt == a.approval and other.receipt == b.approval
    assert plan.pending == (a.questions[0].id,) and plan.pending != other.pending
    assert first.viewpoint == second.viewpoint == "沈禾"
    assert first.stop == second.stop == "目送渡船"
    assert first.start == second.start == "沈禾持有原账册。"
    assert a.graph.actions[1].行动.描述 in first.freedom
    assert "向艄公核对船号" in second.freedom and "向艄公核对船号" not in first.freedom
    for p, v in ((plan, first), (other, second)):
        text = "".join(b.text for b in (*v.blocks, *v.writer_blocks))
        assert p.questions[0].question not in text and "私有初拟" not in text
        assert "章采用收据" not in v.basis
        with pytest.raises(MaterialError, match="unapproved_scene"):
            f.db.read(lambda c, p=p: project(c, f.plan.store, f.snap, p, _questions=True))
    assert not f.plan._adoption()


@pytest.mark.parametrize("dual", ["split"], indirect=True)
def test_case_J07_single_range_retains_intermediate_beats_and_child_projection(dual):
    f, (_, b), (_, root) = dual
    plan, v = view(f, b, root)
    assert v.stop == "目送渡船" and "看清船影" in v.limits and "看见渡船" in v.limits
    f.plan._claim(root)
    child = f.next_task()
    f.db.write(
        lambda c: graph.add(
            c,
            f.b,
            "planning",
            (
                graph.Task(
                    child, "prepare", f.snap.snapshot_id, "试写", "P08", parent=root, chapter=1
                ),
            ),
        )
    )
    again, child_view = view(f, b, root, child)
    assert again.task == plan.task and child_view == v


def test_case_J07_branch_root_review_and_liveness_are_bound(dual):
    f, (a, b), (x, y) = dual
    for permit, root, task in (
        (a, y, y),
        (a, x, y),
        (replace(a, proposal=b.proposal), x, x),
        (replace(a, review=b.review), x, x),
        (replace(a, questions=()), x, x),
    ):
        with pytest.raises(MaterialError):
            view(f, permit, root, task)
    f.db.write(lambda c: c.execute("UPDATE trial_rounds SET status='blocked'").rowcount)
    with pytest.raises(MaterialError):
        view(f, a, x)


@pytest.mark.parametrize("dual", ["unequal"], indirect=True)
def test_case_J07_scene_union_does_not_grant_the_second_scene_more_material(dual):
    f, (_, b), (_, root) = dual
    with pytest.raises(MaterialError, match="unequal_trial_range"):
        view(f, b, root)
