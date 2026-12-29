"""D12. Rebuild from an E05 handoff, with the original chapter and draft left intact."""

import json
from functools import partial

import pytest

from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError
from novel.planning import chapter, ending, volume
from novel.prompts.compile import Block
from novel.workflow import graph
from novel.writing.release import Release
from tests import test_draft as draft
from tests import test_planning_chapter as planning
from tests import test_planning_ending as closing
from tests import test_release as release
from tests.test_draft import approved as approved
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source
from tests.test_planning_chapter import prepared as prepared

pytestmark = pytest.mark.offline


def handoff(approved, targets=("委托3", "行动1结果1")):
    draft.write(approved, draft.PROSE)
    old = draft.start(approved).result()
    _, (_, svc, _, _), s, plan = approved

    def transfer(c):
        if plan.permit:
            ending.revoke(c, s, plan.permit)
        task = c.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0]
        role = "F03" if plan.position.ending else "P07"
        graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(task, "plan", s.snapshot_id, "重编", role, chapter=1),),
        )
        c.execute(
            "INSERT INTO chapter_rebuilds VALUES(?,?,?,?,?,?,?)",
            (svc.book, 1, plan.position.task, old.writer, task, json.dumps(targets), "b" * 64),
        )
        return task

    return svc.db.write(transfer), old


def test_case_D12_rebuild_rechecks_closing_proposal_comparison_and_writer(approved, planned, end):
    worker, material = planned
    api, case, head, previous = approved
    svc = case[1]
    original = release.prepare(approved)
    first = original.draft()
    packet = original.writing.prepare(first.job)
    root, prior = handoff(approved)
    assert packet.frozen.fingerprint == prior.manifest["calls"][0]["packet"]
    history = Block(
        "既发材料",
        packet.compiled.system + "\n" + packet.compiled.user,
        RecordRef(svc.book, "首稿实发", prior.writer, prior.revision),
        scope="private",
        reason=packet.frozen.fingerprint,
    )
    pos = svc.db.read(lambda c: volume.next_chapter(c, head, 1))
    assert pos.task == root and pos.volume.task == previous.position.task
    assert pos.start_receipt == previous.start_receipt
    with pytest.raises(ValueError):
        worker.execute(1)
    with pytest.raises(ValueError):
        worker.adopt()
    with pytest.raises(ValueError):
        worker.schedule()
    closing.send(end, closing.propose())
    with pytest.raises(ValueError):
        worker.schedule()
    closing.send(end, closing.review())
    assert worker.status() == "main"
    new = planning.proposal(material)
    new["当章作用"] = "让交方松手、收方真正拿到原件。"
    new["场次与候选材料编号"][0]["执笔待决项"] = [planning.question()]
    for card, slot, answer in (
        ("P07", "修改范围", new),
        ("P02", "修改边界", planning.report(new, ("已解决",))),
    ):
        (n,) = worker.schedule()
        job = worker.job(n)
        assert job.request.parent == root and job.request.branch == "rebuild"
        text = next(b.text for b in job.blocks if b.slot == slot)
        assert all(k in text for k in ("重编", "R1", "A1", "许川收到原账册"))
        assert all("等船靠岸" not in b.text for b in job.blocks)
        worker = planning.send(material, card, answer)
        if card == "P07":
            with pytest.raises(ValueError):
                worker.adopt()
    with pytest.raises(ValueError, match="comparison_required"):
        chapter.ChapterPlan(material[2], case[2], planning.ROLES).adopt()
    receipt = worker.adopt()
    assert worker.status() == "adopted" and worker.adopt() == receipt and not worker.schedule()
    after = receipt.actual
    assert after.plan == head.plan + 1 and after.last_chapter == 0 and after.memory == head.memory
    plan = svc.db.read(lambda c: chapter.results(c, after))
    assert plan.branch == "rebuild" and plan.version > previous.version
    assert plan.position.task == root and plan.task != previous.task
    assert plan.questions[0].state == "已解决" and not plan.pending
    assert svc.db.read(lambda c: ending.active(c, after, plan.permit)).version == plan.version
    assert plan.permit != previous.permit
    assert svc.db.read(lambda c: chapter.results(c, head)).digest == previous.digest
    again = api, case, after, plan
    assert release.prepare(again).status() == "P08"
    release.send(again, "P08", release.TASK)
    with pytest.raises(DispatchError, match="history_changed"):
        release.prepare(again).job()
    again = partial(api, history=(history,)), case, after, plan
    release.send(again, "W01", release.PASS)
    draft.write(again, "沈禾松了手，许川接过原账册。")
    current = draft.start(again).result()
    assert (
        current.branch == "rebuild"
        and current.writer != prior.writer
        and current.parent == plan.task
    )


def test_case_D12_rebuild_cannot_name_an_absent_obligation(approved, planned, end):
    handoff(approved, ("委托99",))
    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    with pytest.raises(ValueError, match="invalid_rebuild_target"):
        planned[0].schedule()


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_D12_nonclosing_rebuild_stays_on_its_one_open_position(released, prepared):
    _, case, _, _, _, calls, _ = prepared
    svc = case[1]
    proposal = planning.proposal(prepared)
    planning.send(prepared, "P07", proposal)
    worker = planning.send(prepared, "P02", planning.report(proposal))
    s = worker.adopt().actual
    plan = svc.db.read(lambda c: chapter.results(c, s))
    assigned = Release, case, s, plan
    release.send(
        assigned,
        "P08",
        dict(
            给主笔的任务="沈禾持有原账册。沈禾亲手查验渡船的名册，跟许川一起查清1号船，目送渡船。"
        ),
    )
    release.send(assigned, "W01", release.PASS)
    root, _ = handoff(assigned, ("行动1结果1",))
    assert worker.status() == "main"
    proposal["当章作用"] = "把查验名册的结果落实到船号。"
    planning.send(prepared, "P07", proposal)
    fresh = planning.send(prepared, "P02", planning.report(proposal)).adopt().actual
    latest = svc.db.read(lambda c: chapter.results(c, fresh))
    assert latest.position.task == root and latest.chapter == plan.chapter
    assert latest.branch != plan.branch and latest.permit is None and not calls
