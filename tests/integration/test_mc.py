"""MC. Three works in five source editions, independent permissions and locked-branch checks."""

import pytest

from novel.core.rights import RightsError
from novel.library.checks import revoke
from tests.test_gateway_approval import setup as setup
from tests.test_library_checks import sample_checks

pytestmark = pytest.mark.offline


def test_case_MC_sources_plan_draft_book_and_single_edition_withdrawal(tmp_path, setup):
    with sample_checks(tmp_path, setup, range(5)) as env:
        books = [s.prepared.edition.catalog.work_id for s in env.sources]
        versions = {s.ref.version: s for s in env.sources}
        assert len(versions) == 5 and len(set(books)) == 3 and len(set(books[:3])) == 1
        first, second, *_ = env.sources

        def check(req, materials):
            return env.checks.check(req, materials, background=env.background)

        # Compare an ordinary passage against all editions. This is the same plan
        # receipt subsequently presented after revoking exactly one mandatory source.
        ordinary = env.request("plan")
        accepted = check(ordinary, env.sources)
        assert accepted.passed and {x.version for x in accepted.checked} == versions.keys()
        assert env.checks.confirm(accepted, ordinary, env.sources, background=env.background)
        assert not env.calls
        for mode, kind, status in (
            ("plan", "renamed", "replan"),
            ("main", "quoted", "rewrite"),
            ("book", "renamed", "blocked"),
        ):
            subset = env.sources[:3] if mode == "plan" else (first,)
            if mode != "plan":
                prior = len(env.calls)
                clear = check(env.request(mode), subset)
                assert clear.passed and len(env.calls) == prior
            req = env.request(mode, kind)
            result = check(req, subset)
            assert result.cases and not result.gaps and not result.passed
            assert {o.version for o in result.outcomes} == {s.ref.version for s in subset}
            for outcome in result.outcomes:
                assert outcome.status == status and outcome.proof
                assert {p[0] for p in outcome.proof} == {"本书", "原作"}
                for cite in outcome.local:
                    assert req.local.cite(cite.spans) == cite
                source = versions[outcome.version]
                for cite in outcome.external:
                    assert any(
                        cite in r.citations and env.library.recheck(r, r.fingerprint, env.use) == r
                        for case in result.cases
                        for v in case.variants
                        if v.ref == source.ref
                        for r in v.readings
                    )
                if kind == "quoted":
                    assert any(q.spans[0].paragraph == 3 for q in outcome.external)
                    assert any(q.quote == p.quote for q in outcome.local for p in outcome.external)
                else:
                    assert any("熊安" in q.quote for q in outcome.local)
                    assert any("许川" in q.quote for q in outcome.external)
            if mode == "plan":
                assert any(
                    len(case.variants) == 3 and "action" in case.kind for case in result.cases
                )
                plan_tasks = {o.task_id: o.version for o in result.outcomes}
            if mode == "book":
                assert not any(x.public for x in result.outcomes)
        cut = revoke(env.publisher, first.selection.grant, env.ledger, env.owner, env.db, env.book)
        assert cut.readings and cut.tasks
        assert set(cut.tasks) & plan_tasks.keys() == {
            t for t, v in plan_tasks.items() if v == first.ref.version
        }
        assert not env.checks.confirm(accepted, ordinary, env.sources, background=env.background)
        assert not check(ordinary, (second,)).passed
        with pytest.raises(RightsError):
            env.library.prepare(env.use, (first.selection,))
        row = second.readings[0]
        assert env.library.recheck(row, row.fingerprint, env.use) == row
        unaffected = env.db.read(
            lambda c: c.execute(
                """SELECT status,content IS NOT NULL FROM dispatch_replies JOIN
                    originality_reviews USING(book_id,task_id) WHERE version=?""",
                (second.ref.version,),
            ).fetchall()
        )
        assert unaffected and all(tuple(r) == ("accepted", 1) for r in unaffected)
