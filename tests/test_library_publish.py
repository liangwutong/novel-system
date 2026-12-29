"""G04. Real two-volume G03 handoff, PG/pgvector, local CPU encoder. No remote model."""

from dataclasses import replace
from functools import partial
from uuid import uuid4

import pytest

from novel.core.rights import Action, Grant, RightsError, Rule, Selection, Use
from tests import test_library_processes as story

pytestmark = pytest.mark.offline


@pytest.fixture(scope="module")
def encoder():
    from ops.encoder import Encoder

    with Encoder() as worker:
        yield worker


@pytest.fixture
def book(tmp_path, monkeypatch, encoder):
    from novel.library.evidence import Evidence
    from novel.library.index import Index, Lexicon
    from novel.library.publish import Builder, Publication, Recipe
    from ops.library import database, sandbox

    def local_terms(value, **kwargs):
        if isinstance(value, Grant) and kwargs.get("name") == "过程许可":
            kwargs["rules"] += tuple(
                Rule(a, value.rules[0].bounds)
                for a in (Action.EMBED, Action.SEARCH, Action.COMPARE)
            )
            kwargs["name"] = uuid4().hex
        return replace(value, **kwargs)

    monkeypatch.setattr(story, "replace", local_terms)
    with story.source(tmp_path, monkeypatch) as (service, r, grant, _):
        r.frames = [
            (("L02", "main"), story.proposal()),
            *story.review((2, 4), kind="因果"),
            *story.review((3,), kind="当场听见"),
        ]
        result = service.run(summaries=False)
        assert result.stamp == grant.fingerprint
        prepared = service.review.prepared
        use = Use(grant.subject, grant.project, grant.purpose, Action.SEARCH)
        section = Selection(grant, prepared.sections[0])
        with (
            sandbox(grant.subject, grant.project, service.reader.now) as (
                builder,
                approve,
                library,
            ),
        ):
            prepared.publish(builder, approve, grant)
            lex = Lexicon(("渡牌", "阿青", "石头"))
            query = partial(database, "query")
            stage = Builder(Index(partial(database, "stage"), library, encoder, lex))
            publisher = Publication(partial(database, "publish"), library)
            public = Publication(query, library)
            recipe = Recipe("C02.1", "L01.1", ("deepseek-flash",), "T01.1")
            try:
                yield (
                    stage,
                    publisher,
                    public,
                    use,
                    section,
                    prepared,
                    result,
                    recipe,
                    approve,
                    Index(query, library, encoder, lex),
                    Evidence(query, library),
                )
            finally:
                approve.revoke(grant)


def test_case_G04_missing_coverage_or_foreign_permit_cannot_publish(book):
    stage, publisher, public, use, section, prepared, result, recipe, *_ = book
    for wrong in (replace(result, groups=()), replace(result, stamp="0" * 64)):
        with pytest.raises(RightsError):
            stage.stage(use, section.grant, prepared=prepared, result=wrong, recipe=recipe)
    assert public.current(use, section.grant) is None
    with pytest.raises(RightsError):
        publisher.activate(use, section.grant, "1" * 64, expected=None)


def test_case_G04_unfinished_and_revoked_builds_are_not_readable(book):
    stage, publisher, public, use, s, prepared, result, recipe, approve, index, evidence = book
    grant = s.grant
    release = stage.stage(use, grant, prepared=prepared, result=result, recipe=recipe)
    assert not public.current(use, grant) and not evidence.read(use, s)
    with pytest.raises(RightsError):
        index.ordered(use, s, release.indexes[0])
    publisher.activate(use, grant, release.batch, expected=None)
    assert public.current(use, grant) == release
    assert [h.citation.quote for h in index.ordered(use, s, release.indexes[0])] == list(story.TEXT)
    assert [m.number for m in evidence.read(use, s, kind="member", event=4)] == [4]
    assert [m.data.person for m in evidence.read(use, s, kind="awareness")] == [3]
    approve.revoke(grant)
    for call in (
        lambda: public.current(use, grant),
        lambda: publisher.activate(use, grant, release.batch, expected=release.batch),
        lambda: index.ordered(use, s, release.indexes[0]),
    ):
        with pytest.raises(RightsError):
            call()


def test_case_G04_resume_revision_diff_both_modes_rollback_and_concurrent_revoke(book, monkeypatch):
    from novel.library.evidence import Name
    from ops.library import database

    stage, publisher, public, use, s, prepared, result, recipe, approve, index, evidence = book
    grant = s.grant
    compare = replace(use, mode=Action.COMPARE)

    def build(data):
        return stage.stage(use, grant, prepared=prepared, result=data, recipe=recipe)

    first = build(result)
    assert {ref.mode for ref in first.indexes} == {"search", "compare"}
    publisher.activate(use, grant, first.batch, expected=None)
    old = first.indexes[0]
    original = index.encoder.encode
    calls = []

    def interrupt(texts):
        calls.extend(texts)
        raise InterruptedError("between_chunks")

    (group,) = result.groups

    def alias(person):
        rows = tuple(
            replace(row, data=row.data.model_copy(update={"person": person}))
            if isinstance(row.data, Name) and row.number == person + 1
            else row
            for row in group.records
        )
        return replace(result, groups=(replace(group, records=rows),))

    revised = alias(1)
    monkeypatch.setattr(index.encoder, "encode", interrupt)
    with pytest.raises(InterruptedError):
        build(revised)
    assert public.current(use, grant) == first
    assert [hit.citation.quote for hit in index.ordered(use, s, old)] == list(story.TEXT)
    with database("stage") as db:
        pending = db.execute(
            """SELECT i.batch,count(*) FROM archive.release_indexes i JOIN archive.index_parts p
          USING(catalog,stamp,build) WHERE i.stamp=%s AND i.batch<>%s GROUP BY i.batch""",
            (grant.fingerprint, first.batch),
        ).fetchone()
    assert pending and 0 < pending[1] < old.total
    with pytest.raises(RightsError, match="batch_not_ready"):
        publisher.activate(use, grant, pending[0], expected=first.batch)
    expected = tuple(calls)
    calls.clear()

    def count(texts):
        calls.extend(texts)
        return original(texts)

    monkeypatch.setattr(index.encoder, "encode", count)
    second = build(revised)
    assert tuple(calls) == expected and len(calls) == 2 and second.batch == pending[0]
    calls.clear()
    assert build(revised) == second and not calls
    assert public.current(use, grant) == first
    impact = stage.impact(use, grant, first.batch, second.batch, paragraph=2)
    assert impact.changed == (("name", 2),)
    assert {("event", 2), ("member", 2), ("process", 1)} <= set(impact.affected)
    assert ("member", 1) not in impact.affected
    assert set(impact.vectors) == {("event", 2), ("scene", 2)}
    other = stage.impact(use, grant, first.batch, second.batch, paragraph=1)
    assert not other.affected and not other.vectors
    with pytest.raises(RightsError, match="stale_head"):
        publisher.activate(use, grant, second.batch, expected=None)
    assert publisher.activate(use, grant, second.batch, expected=first.batch) == second
    assert public.current(compare, grant) == second
    assert [x.number for x in index.ordered(compare, s, second.indexes[1], people=(1,))] == [1, 2]
    assert [x.data.person for x in evidence.read(use, s, kind="name", number=2)] == [1]
    with pytest.raises(RightsError, match="missing_generation"):
        index.ordered(use, s, old)
    publisher.activate(use, grant, first.batch, expected=second.batch)
    assert [x.number for x in index.ordered(use, s, old, people=(1,))] == [1]
    assert [x.data.person for x in evidence.read(use, s, kind="name", number=2)] == [2]

    def withdraw_during_inference(texts):
        vectors = original(texts)
        approve.revoke(grant)
        return vectors

    monkeypatch.setattr(index.encoder, "encode", withdraw_during_inference)
    # Changing only mention 3 would leave its acquisition pointing to a noncanonical name.
    with pytest.raises(RightsError, match="unknown_person"):
        build(alias(2))
    with pytest.raises(RightsError, match="inactive_permit"):
        build(alias(3))
    with database("stage") as db:
        for table in (
            "releases",
            "release_rows",
            "release_members",
            "release_edges",
            "release_passages",
            "release_indexes",
            "release_ready",
            "index_builds",
            "index_parts",
            "index_people",
        ):
            assert not db.execute(
                f"SELECT FROM archive.{table} WHERE stamp=%s", (grant.fingerprint,)
            ).fetchone()
