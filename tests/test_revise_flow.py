"""E05. Fixed V01/V02/W01/V04 replies use the real provisional book and approval services."""

import pytest

from novel.planning import ending
from novel.verify import extract, overlap, review
from novel.workflow import graph
from tests import test_candidate_overlap as compare
from tests import test_review_flow as flow
from tests.test_candidate_overlap import approved as approved
from tests.test_candidate_overlap import assigned as assigned
from tests.test_candidate_overlap import base as base
from tests.test_candidate_overlap import comparison_for as comparison_for
from tests.test_candidate_overlap import end as end
from tests.test_candidate_overlap import fixture as fixture
from tests.test_candidate_overlap import library as library
from tests.test_candidate_overlap import opened as opened
from tests.test_candidate_overlap import planned as planned
from tests.test_candidate_overlap import ready as ready
from tests.test_candidate_overlap import released as released
from tests.test_candidate_overlap import source as source
from tests.test_draft import PASS, prepare, transport

pytestmark = pytest.mark.offline


def judged(state, library):
    flow.setup_review(state, flow.INTENT, [])
    flow.send(state, 1, "independent")
    flow.send(state, 2, "compare")
    audit = flow.audit(state).result()
    assert audit.status == "revision" and audit.hard_targets
    worker = compare.run(overlap, state, library, effective=review.assessed)
    verdict = worker.run()
    assert verdict.passed
    return worker, verdict


def amend(state, compared, replay=None):
    from novel.verify.revise import Revision

    return Revision(prepare(state, replay), *compared)


def approve(state, compared):
    run = amend(state, compared)
    assert run.status() == "W01"
    job = run.job()
    assert job.schema.key.card == "W01" and len(job.review_items) == 1
    writer, packet = job.review_items[0]
    assert writer.schema.key.card == "V04" and not writer.tools and not writer.external
    assert packet.compiled.template.parts == ("B02", "V04")
    assert "船主等着结账" not in packet.compiled.user
    frozen = run.release.gateway.prepare(job).frozen
    replay, _ = transport(state[1], job.step, frozen, PASS)
    amend(state, compared, replay).execute()
    replay.finish()
    assert amend(state, compared).status() == "V04"
    return packet


def send_text(state, compared, packet, text):
    from tests.test_revise_writer import tape

    replay = tape(state, packet, text)
    f = packet.frozen
    run = amend(state, compared, replay)
    assert run.release.writing.prepare(run.job()).frozen == f
    run.execute()
    replay.finish()


def test_case_E05_new_version_must_reenter_all_checks(approved, library):
    from novel.verify import revise

    _, (_, svc, store, _), snapshot, plan = approved
    result = judged(approved, library)
    worker, initial = result
    run = amend(approved, result)
    assert run.schedule() == "W01"
    assert amend(approved, result).schedule() == "W01"
    packet = approve(approved, result)
    assert "字数只供估计" in packet.compiled.user and "不含两侧接缝" in packet.compiled.user
    send_text(approved, result, packet, flow.DONE)
    run = amend(approved, result)
    assert run.status() == "assemble"
    updated = run.execute()
    assert updated.text == flow.DONE and updated.revision == initial.candidate.revision + 1
    assert updated.writer != initial.candidate.writer
    assert (updated.extract_task, updated.comparison_task) != (
        initial.candidate.extract_task,
        initial.candidate.comparison_task,
    )
    assert run.result() == updated and run.status() == "verify"
    assert not worker.confirm(initial)
    with pytest.raises(ValueError):
        svc.db.read(lambda c: review.results(c, store, snapshot, plan.task))
    current = compare.run(overlap, approved, library, effective=review.assessed)
    v1 = flow.pickup.agent(extract, approved)
    v2 = flow.audit(approved)
    fresh = revise.Recheck(v1, v2, current)
    assert fresh.next() == ("V01", 1)
    flow.pickup.send(extract, approved, 1, flow.pickup.answer(flow.item(flow.DONE)))
    assert fresh.next() == ("V02", 1)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    assert fresh.next() == ("C08", 1)
    report = fresh.execute()
    assert report.passed and current.confirm(report) and report.candidate == updated
    effective = svc.db.read(lambda c: review.effective(c, store, snapshot, plan.task))
    assert effective.changes[0].source.quote == flow.DONE
    assert effective.changes[0].source.source == updated.version.text.source
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == snapshot
    assert svc.db.read(lambda c: ending.active(c, snapshot, plan.permit))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def test_case_E05_cannot_start_with_interrupted_check_or_revoked_permit(approved, library):
    _, (_, svc, _, _), snapshot, plan = approved
    result = judged(approved, library)
    library.outage = True
    with pytest.raises(ValueError):
        amend(approved, result).schedule()
    library.outage = False
    run = amend(approved, result)
    assert run.schedule() == "W01"
    svc.db.write(lambda c: ending.revoke(c, snapshot, plan.permit))
    with pytest.raises(ValueError):
        run.job()
    assert not svc.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM task_calls a JOIN tasks t USING(book_id,task_id) WHERE t.acceptance='V04'"
        ).fetchone()
    )


def test_case_E05_unchanged_keeps_hard_error_and_exhaustion_survives_restart(approved, library):
    _, (_, svc, store, _), snapshot, plan = approved
    compared = judged(approved, library)
    verdict = flow.audit(approved).result()
    for i in (1, 2):
        run = amend(approved, compared)
        assert run.schedule() == "W01"
        job = run.job()
        assert len([b for b in job.blocks if b.slot == "既发材料"]) == i
        packet = approve(approved, compared)
        send_text(approved, compared, packet, flow.INTENT)
        assert amend(approved, compared).execute() == "unchanged"
        assert flow.audit(approved).result() == verdict
    assert amend(approved, compared).schedule() == "exhausted"
    assert not svc.db.read(lambda c: c.execute("select 1 from chapter_rebuilds").fetchone())
    with pytest.raises(ValueError):
        svc.db.read(lambda c: review.effective(c, store, snapshot, plan.task))
    assert svc.db.read(lambda c: ending.active(c, snapshot, plan.permit))
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM candidate_handoffs").fetchone()[0])
        == 1
    )


def test_case_E05_second_failure_is_one_rebuild_only_with_funds(
    approved, library, tmp_path, planned, end
):
    from novel.planning import volume
    from novel.verify.revise import rebuild
    from tests.test_revise_allowance import funded

    _, (_, svc, store, _), snapshot, plan = approved
    compared = judged(approved, library)
    for i in (1, 2):
        worker = amend(approved, compared)
        with pytest.raises(ValueError, match="repairs_incomplete"):
            rebuild(worker, 50)
        assert worker.schedule() == "W01"
        approve_text = approve(approved, compared)
        text = ("沈禾刚刚伸手，许川还在等。", "许川摊开手掌，账册仍在沈禾手里。")[i - 1]
        send_text(approved, compared, approve_text, text)
        obj = amend(approved, compared).execute()
        assert obj.text == text
        flow.pickup.send(extract, approved, 1, flow.pickup.answer())
        assert flow.pickup.agent(extract, approved).schedule() == ()
        flow.send(approved, 1, "independent")
        flow.send(approved, 2, "compare")
        assert flow.audit(approved).result().status == "revision"
        check = compare.run(overlap, approved, library, effective=review.assessed)
        compared = check, check.run()
        assert compared[1].passed
    run = amend(approved, compared)
    assert run.schedule() == "exhausted"
    with pytest.raises(ValueError, match="budget_unknown"):
        rebuild(run, 50)
    with funded(run.release, tmp_path):
        with pytest.raises(ValueError, match="budget_insufficient"):
            rebuild(run, 0)
        assert svc.db.read(lambda c: ending.active(c, snapshot, plan.permit))
        root = rebuild(run, 50)
    assert root == rebuild(amend(approved, compared), 50)
    assert root != plan.position.task

    def corrupt(c):
        c.execute("UPDATE chapter_rebuilds SET root=original")
        volume.next_chapter(c, snapshot, 1)

    with pytest.raises(ValueError):
        svc.db.write(corrupt)
    assert svc.db.read(lambda c: graph.current(c, svc.book, root)["acceptance"]) == "F03"
    with pytest.raises(ValueError):
        svc.db.read(lambda c: ending.active(c, snapshot, plan.permit))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    assert svc.db.read(lambda c: volume.next_chapter(c, snapshot, 1)).task == root

    from functools import partial

    from novel.planning import chapter
    from novel.verify.revise import rebuild_history
    from tests import test_draft as draft
    from tests import test_planning_chapter as planning
    from tests import test_planning_ending as closing
    from tests import test_release as release

    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    material = planned[1]
    proposal = planning.proposal(material)
    planning.send(material, "P07", proposal)
    adopted = planning.send(material, "P02", planning.report(proposal)).adopt().actual
    new = svc.db.read(lambda c: chapter.results(c, adopted))
    assert new.permit != plan.permit and new.branch == "rebuild"
    history = svc.db.read(lambda c: rebuild_history(c, adopted))
    assert len(history) == 3 and all(b.scope == "private" for b in history)
    assert svc.db.read(lambda c: rebuild_history(c, adopted)) == history
    again = partial(approved[0], history=history), approved[1], adopted, new
    release.send(again, "P08", release.TASK)
    release.send(again, "W01", release.PASS)
    draft.write(again, flow.DONE)
    assert draft.start(again).result().text == flow.DONE
    svc.db.write(lambda c: c.execute("UPDATE rebuild_disclosures SET original_calls='[]'").rowcount)
    with pytest.raises(ValueError, match="changed_rebuild_history"):
        svc.db.read(lambda c: rebuild_history(c, adopted))
