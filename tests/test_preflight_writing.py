"""E08. Check actual approved packets for the one selected manuscript, including retries."""

from functools import partial

import pytest

from tests import test_draft as draft
from tests import test_release as release
from tests import test_revise_flow as repair
from tests.test_revise_flow import approved as approved
from tests.test_revise_flow import assigned as assigned
from tests.test_revise_flow import base as base
from tests.test_revise_flow import comparison_for as comparison_for
from tests.test_revise_flow import end as end
from tests.test_revise_flow import fixture as fixture
from tests.test_revise_flow import library as library
from tests.test_revise_flow import opened as opened
from tests.test_revise_flow import planned as planned
from tests.test_revise_flow import ready as ready
from tests.test_revise_flow import released as released
from tests.test_revise_flow import source as source

pytestmark = pytest.mark.offline


def test_case_E08_local_origins_wire_and_current_send_permission(approved):
    from novel.commit.preflight.writing import verify

    draft.write(approved, draft.PROSE)
    chosen = draft.start(approved).result()
    r = release.prepare(approved)
    (packet,) = chosen.manifest["calls"]
    assert r.db.read(lambda c: verify(c, r, chosen)) == (packet["packet"],)

    def damaged(c, sql):
        assert c.execute(sql, (chosen.writer,)).rowcount == 1
        verify(c, r, chosen)

    for sql in (
        "UPDATE writing_candidates SET origins='{}' WHERE task_id=?",
        "UPDATE dispatch_replies SET content='错稿' WHERE task_id=?",
        "UPDATE task_calls SET input_sha256=lower(hex(zeroblob(32))) WHERE task_id=?",
        "UPDATE tasks SET result_ref='错绑' WHERE task_id=?",
    ):
        with pytest.raises((ValueError, PermissionError)):
            r.db.write(lambda c, sql=sql: damaged(c, sql))
    assert r.gateway.approval.revoke(packet["packet"]) == 1
    with pytest.raises(ValueError, match="changed_history"):
        r.db.read(lambda c: verify(c, r, chosen))


@pytest.mark.parametrize("keep", [True, False])
def test_case_E08_prefix_checked_before_supplement_without_future_disclosures(approved, keep):
    from novel.commit.preflight.writing import verify

    draft.write(approved, (draft.START if keep else "") + "他想了", "length")
    draft.review(approved)
    draft.write(approved, draft.END)
    chosen = draft.start(approved).result()
    r = release.prepare(approved)
    first, last = [e["packet"] for e in chosen.manifest["calls"]]
    assert r.db.read(lambda c: verify(c, r, chosen)) == ((first, last) if keep else (last,))
    assert r.gateway.approval.revoke(last) == 1
    with pytest.raises(PermissionError):
        r.db.read(lambda c: verify(c, r, chosen))


def _revise(approved, compared, text):
    run = repair.amend(approved, compared)
    assert run.schedule() == "W01"
    actual = repair.approve(approved, compared)
    repair.send_text(approved, compared, actual, text)
    return run.execute()


def test_case_E08_rejected_replacement_is_history_only(approved, library):
    from novel.commit.preflight.writing import verify

    compared = repair.judged(approved, library)
    assert _revise(approved, compared, repair.flow.INTENT) == "unchanged"
    chosen = _revise(approved, compared, repair.flow.DONE)
    r = release.prepare(approved)
    expected = tuple(x["packet"] for x in chosen.manifest["calls"])
    assert len(expected) == 2 and r.db.read(lambda c: verify(c, r, chosen)) == expected
    with pytest.raises(ValueError):
        r.db.read(lambda c: verify(c, r, compared[1].candidate))
    r.db.write(
        lambda c: c.execute("UPDATE candidate_repairs SET disclosure='改动' WHERE turn=1").rowcount
    )
    with pytest.raises(ValueError):
        r.db.read(lambda c: verify(c, r, chosen))


def test_case_E08_rebuilt_branch_inherits_prior_exposures_not_their_text(
    approved, library, tmp_path, planned, end
):
    from novel.commit.preflight.writing import verify
    from novel.planning import chapter
    from novel.verify.revise import rebuild, rebuild_history
    from tests import test_planning_chapter as planning
    from tests import test_planning_ending as closing
    from tests.test_revise_allowance import funded

    compared = repair.judged(approved, library)
    for _ in range(2):
        assert _revise(approved, compared, repair.flow.INTENT) == "unchanged"
    run = repair.amend(approved, compared)
    with funded(run.release, tmp_path):
        rebuild(run, 50)
    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    material = planned[1]
    proposal = planning.proposal(material)
    planning.send(material, "P07", proposal)
    s = planning.send(material, "P02", planning.report(proposal)).adopt().actual
    db = run.db
    plan = db.read(lambda c: chapter.results(c, s))
    history = db.read(lambda c: rebuild_history(c, s))
    assert plan.branch == "rebuild" and len(history) == 3
    again = partial(approved[0], history=history), approved[1], s, plan
    release.send(again, "P08", release.TASK)
    release.send(again, "W01", release.PASS)
    draft.write(again, repair.flow.DONE)
    r = release.prepare(again)
    chosen = draft.start(again).result()
    assert db.read(lambda c: verify(c, r, chosen)) == (chosen.manifest["calls"][0]["packet"],)
    db.write(lambda c: c.execute("UPDATE rebuild_disclosures SET original_calls='[]'").rowcount)
    with pytest.raises(ValueError):
        db.read(lambda c: verify(c, r, chosen))


def test_case_E08_volume_title_is_prior_disclosure_not_body(released, end, request):
    from novel.commit.preflight.writing import verify
    from novel.verify import titles
    from tests import test_titles as naming

    _, case, _, s, _ = end
    source = (titles, case, s)
    rule = naming.policy(source, "拟题")
    for mode, answer in (("main", naming.ALLOW), ("volume", "白帆"), ("title", naming.ALLOW)):
        naming.send(source, rule, mode, answer)
    session, _ = naming.session(source, rule)
    assert session.result().title == "白帆"
    history = session.sent()
    api, *args = request.getfixturevalue("assigned")
    current = (partial(api, history=history), *args)
    release.send(current, "P08", release.TASK)
    release.send(current, "W01", release.PASS)
    draft.write(current, draft.PROSE)
    r = release.prepare(current)
    chosen = draft.start(current).result()
    actual = r.db.read(lambda c: verify(c, r, chosen))
    assert len(history) == 1 and actual == (chosen.manifest["calls"][0]["packet"],)
    assert history[0].reason not in actual
