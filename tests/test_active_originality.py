"""Originality gates on the current provider route with self-authored, scoped excerpts."""

from dataclasses import replace

import pytest

from novel.core.rights import RightsError
from novel.library.checks import revoke
from tests.test_active_library import native_tapes as native_tapes
from tests.test_library_checks import sample_checks
from tests.test_library_review import OUTSIDE, answer
from tests.test_library_review import api as api
from tests.test_library_review import fixture as fixture
from tests.test_library_review import prepare as prepare
from tests.test_library_review import setup as setup

pytestmark = pytest.mark.offline


def test_case_C07_active_plan_cannot_replay_a_withdrawn_pair(api, prepare):
    first, issue, tape, ledger, grant = prepare(mode="plan")
    tape.frames = [("plan", answer(issue, "重新构思"))]
    result = first.run(issue)
    assert result.status == "replan" and result.proof
    (((card, mode), user),) = tape.calls
    assert (card, mode) == ("L07", "plan")
    assert issue.case.local[0].quote in user and OUTSIDE[0] in user
    assert all(t not in user for t in OUTSIDE[1:])
    assert OUTSIDE[0] not in result.public
    restored = api.Review(first.gateway, first.reader, first.use, grant)
    assert restored.run(issue) == result
    ledger.revoke(grant)
    for candidate in (issue, replace(issue, candidate="0" * 64)):
        with pytest.raises((ValueError, PermissionError)):
            restored.run(candidate)
    assert len(tape.calls) == 1


def test_case_C08_active_quoted_draft_rewrite_and_locked_block(tmp_path, setup):
    with sample_checks(tmp_path, setup) as env:
        for mode, status in (("main", "rewrite"), ("book", "blocked")):
            clean = env.request(mode)
            prior = len(env.calls)
            assert env.checks.check(clean, env.sources, background=env.background).passed
            assert len(env.calls) == prior
            req = env.request(mode, "quoted")
            result = env.checks.check(req, env.sources, background=env.background)
            assert not result.passed and not result.gaps and result.outcomes
            assert {key for key, _ in env.calls[prior:]} == {("L07", mode)}
            for decision in result.outcomes:
                assert decision.proof and decision.status == status
                assert any(q.quote == t.quote for q in decision.local for t in decision.external)
                if mode == "book":
                    assert not decision.public


def test_case_MC_active_revoke_one_edition_before_reopening_a_draft(tmp_path, setup):
    with sample_checks(tmp_path, setup, indices=(0, 1, 3, 4)) as env:
        a, b, *others = env.sources
        assert len({s.prepared.edition.catalog.work_id for s in env.sources}) == 3
        assert a.ref.version != b.ref.version
        request = env.request("plan")
        receipt = env.checks.check(request, env.sources, background=env.background)
        assert receipt.passed and not env.calls
        rival = env.request("plan", "renamed")
        challenged = env.checks.check(rival, (a, b), background=env.background)
        assert {r.version for r in challenged.outcomes} == {a.ref.version, b.ref.version}
        assert all(r.status == "replan" and r.proof for r in challenged.outcomes)
        assert {key for key, _ in env.calls} == {("L07", "plan")}
        cut = revoke(env.publisher, a.selection.grant, env.ledger, env.owner, env.db, env.book)
        assert {r.task_id for r in challenged.outcomes if r.version == a.ref.version} <= set(
            cut.tasks
        )
        assert not {
            r.task_id for r in challenged.outcomes if r.version == b.ref.version
        }.intersection(cut.tasks)
        assert not env.checks.confirm(receipt, request, env.sources, background=env.background)
        with pytest.raises(RightsError):
            env.library.prepare(env.use, (a.selection,))
        for source in (b, *others):
            row = source.readings[0]
            assert env.library.recheck(row, row.fingerprint, env.use) == row
