"""E05. Revising a signed winner must neither elect it again nor expose its sibling."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.planning import chapter
from novel.verify import extract, overlap, review
from novel.verify.revise import Recheck, Revision, writer
from novel.writing.release import Release
from tests import test_candidate_extract as pickup
from tests import test_candidate_overlap as compare
from tests import test_select_trial as selection
from tests import test_trial_run as demo
from tests.test_candidate_overlap import library as library
from tests.test_scene_chain import base as base
from tests.test_scene_chain import comparison_for as comparison_for
from tests.test_scene_chain import fixture as fixture
from tests.test_scene_chain import opened as opened
from tests.test_scene_chain import ready as ready
from tests.test_scene_chain import released as released
from tests.test_scene_chain import source as source
from tests.test_transfer import action

pytestmark = demo.pytestmark


@pytest.fixture
def approved(opened):
    # The comparison library only needs the account and book, not a second P07.
    return None, opened[1][1]


def _extract(text):
    first = action(text.splitlines()[0], "沈禾", "原账册", "查验", "已查验", "查清1号船")
    first["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    return pickup.answer(first, coverage=range(1, len(text.splitlines()) + 1))


@pytest.mark.parametrize("revoke", [False, True])
def test_case_E05_only_elected_draft_repaired_with_its_actual_history(opened, library, revoke):
    from novel.commit.preflight import writing

    selector, tape, _, branches, reply = selection._pair(opened)
    pair = selector.work.run()
    tape.expect("W01", "main", demo.public.PASS)
    tape.expect("W05", "trial", dict(reply, 决定="均可", 决定性差别="两稿都查验后目送渡船。"))
    snapshot = selector.adopt().actual
    f = selector.flow
    plan = f.db.read(lambda c: chapter.results(c, snapshot))
    selector.work.receivers["V01"] = pickup.WHO
    tape.store = f.plan.store
    release = Release(selector.gateway, tape.store, selector.work.receivers, snapshot)
    old = selector.handoff()
    assert old.branch == branches[0] and old.text == demo.A
    for entry in pair.eligible:
        # A T12 trial object, even the winning one, cannot itself authorize a revision.
        with pytest.raises(MaterialError, match="wrong_revision_source"):
            writer.history(release, entry.report.draft, old)
    tape.expect("V01", "main", _extract(old.text))
    tape.expect("V02", "compare", "repair")
    assert selector.run().status == "revision"
    case = None, opened[1][1], snapshot, plan
    comparison = compare.run(overlap, case, library, effective=review.assessed)
    prior = comparison.run()
    assert prior.passed
    run = Revision(release, comparison, prior)
    other = next(e.report.draft for e in pair.eligible if e.branch != old.branch)
    fake = replace(old, writer=other.job.request.task_id)
    with pytest.raises(MaterialError):
        Revision(release, comparison, replace(prior, candidate=fake)).schedule()
    assert run.schedule() == "W01"
    job = run.job()
    history = [b for b in job.blocks if b.slot == "既发材料"]
    initial = old.manifest["calls"][0]
    assert [(b.text, b.reason) for b in history] == [(initial["disclosure"], initial["packet"])]
    tape.expect("W01", "main", demo.public.PASS)
    run.execute()
    assert run.status() == "V04"
    if revoke:
        assert release.gateway.approval.revoke(initial["packet"]) == 1
        with pytest.raises(MaterialError, match="changed_history"):
            run.execute()
        assert not tape.queue and not any(k[0] == "V04" for k, _, _ in tape.calls)
        return
    draft = run.job()
    assert not draft.external and draft.request.expected == snapshot
    assert draft.request.branch == old.branch
    text = "沈禾把原账册摊到石阶上，指着朱印，终于查清1号船。"
    tape.expect("V04", "main", text)
    run.execute()
    assert run.status() == "assemble"
    revised = Revision(release, comparison, prior).execute()
    assert revised.writer != old.writer and revised.revision == old.revision + 1
    assert revised.manifest["selection"] == old.manifest["selection"]
    assert revised.manifest["calls"][0] == initial and revised.text.startswith(text)
    assert revised.manifest["calls"][1]["mode"] == "main"
    assert not comparison.confirm(prior)
    assert run.result() == revised
    tape.expect("V01", "main", _extract(revised.text))
    tape.expect("V02", "compare", None)
    extra = extract.Extraction(selector.gateway, tape.store, pickup.WHO, snapshot, plan.task)
    audit = review.Audit(selector.gateway, tape.store, demo.WHO, snapshot, plan.task)
    current = compare.run(overlap, case, library, effective=review.assessed)
    repair = Recheck(extra, audit, current)
    for card in ("V01", "V02", "C08"):
        assert repair.next()[0] == card
        result = repair.execute()
    assert result.passed and current.confirm(result)
    assert not tape.queue
    assert [k for k, _, _ in tape.calls[8:]] == [
        ("V01", "main"),
        ("V02", "compare"),
        ("W01", "main"),
        ("V04", "main"),
        ("V01", "main"),
        ("V02", "compare"),
    ]
    assert not any("向艄公核对船号" in msg or "艄公冲着缆绳" in msg for _, msg, _ in tape.calls[8:])
    assert f.db.read(lambda c: writing.verify(c, release, revised)) == tuple(
        call["packet"] for call in revised.manifest["calls"]
    )
    assert release.gateway.approval.revoke(initial["packet"]) == 1
    with pytest.raises(MaterialError, match="changed_history"):
        run.result()
