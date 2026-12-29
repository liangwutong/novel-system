"""G05/G07. Use only the held catalogue, with the actual local reader and ledger."""

from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from novel.core.rights import Action, RightsError, Selection, Use
from novel.library.read import Admission, from_library
from novel.library.retrieve import Access, ProjectSource, Source
from novel.storage.sqlite import Database
from ops import learning_path
from tests.test_library_ingest import book as book
from tests.test_library_ingest import local
from tests.test_library_retrieve import ID, TOKEN, query

pytestmark = pytest.mark.offline


def test_case_G05_catalog_preserves_local_edits_and_selection(book, tmp_path):
    manifest, _, prepare, _ = book
    edition = prepare()
    _, _, grant = local(tmp_path, edition)
    use = Use(grant.subject, grant.project, grant.purpose, Action.SEARCH)
    selection = Selection(grant, edition.sections[0])
    source = Source(selection, ("本地核定",))
    permit = Access(ID, TOKEN, use, (source,), excludes=("避开",), genres=("本题",))
    supplied = {edition.version: edition}
    assert learning_path.catalog_access(permit, supplied) == permit
    blank = replace(permit, sources=(Source(selection),))
    assert learning_path.catalog_access(blank, {}) == blank
    assert learning_path.catalog_access(blank, supplied) == replace(
        permit, sources=(Source(selection, ("玄幻", "悬疑")),)
    )
    other = prepare(replace(manifest, revision=2))
    with pytest.raises(RightsError, match="wrong_edition"):
        learning_path.catalog_access(permit, {edition.version: other})


def test_case_G07_formal_reads_keep_both_projects_and_recheck_admission(
    book, tmp_path, monkeypatch
):
    from contextlib import contextmanager, nullcontext

    from ops import encoder
    from ops.library import formal

    manifest, _, prepare, _ = book
    a = prepare()
    b = prepare(replace(manifest, revision=2, genres=("志怪",)))
    _, _, g = local(tmp_path, a)
    other = replace(g, project="另一书", catalog=b.version)
    use = Use(g.subject, g.project, g.purpose, Action.SEARCH)
    use2 = replace(use, project=other.project)
    permit = Access(
        ID,
        TOKEN,
        use,
        (
            Source(Selection(g, a.sections[0])),
            ProjectSource(Selection(other, b.sections[0]), use=use2),
        ),
        genres=("探案",),
    )
    raw = query()
    key = sha256(raw).hexdigest()
    active = Admission(permit, 1, 2)

    def access(identity):
        return active if identity == key else None

    opened = []

    @contextmanager
    def opening(scope, project, now):
        opened.append(project)
        yield SimpleNamespace(), pytest.fail

    monkeypatch.setattr(formal, "query", opening)
    for name in ("Encoder", "Reranker"):
        monkeypatch.setattr(encoder, name, lambda: nullcontext(SimpleNamespace(version="3" * 64)))
    with Database(tmp_path / "both.db", subject=g.subject, book_id="learning_" + ID) as db:

        def load(packet):
            return learning_path.formal_reads(
                None,
                db,
                packet,
                access=access,
                prepared={a.version: a, b.version: b},
                now=lambda: None,
            )

        with pytest.raises(RightsError, match="unapproved_question"), load(query("偷换问题")):
            pytest.fail("不得打开未批准的问题")
        assert not opened
        with load(raw) as reads:
            assert opened == [g.project, other.project]
            assert reads.permit.genres == ("探案",)
            assert [s.genres for s in reads.permit.sources] == [("玄幻", "悬疑"), ("志怪",)]
            assert reads.permit.use_for(other) == use2 and not reads.history()
            active = replace(active, reads=1)
            with pytest.raises(RightsError, match="changed_admission"):
                reads.history()


def test_case_G07_catalog_access_revoked_between_search_and_read(book, tmp_path):
    edition = book[2]()
    reader, ledger, grant = local(tmp_path, edition)
    use = Use(grant.subject, grant.project, grant.purpose, Action.SEARCH)
    source = ProjectSource(Selection(grant, edition.sections[0]), use=use)
    permit = Access(ID, TOKEN, replace(use, project="两书"), (source,))
    raw = query()
    key = sha256(raw).hexdigest()
    supplied = {edition.version: edition}

    def current(identity):
        if identity != key:
            return None
        ledger.require_active((grant,))
        return permit

    encoder = SimpleNamespace(version="8" * 64)
    search = learning_path.retriever(
        reader, encoder, current, database=pytest.fail, prepared=supplied
    )
    with pytest.raises(RightsError, match="unapproved_question"):
        search.search(query("改问"))
    accepted = search.access(key)
    assert accepted.sources == (replace(source, genres=("玄幻", "悬疑")),)
    assert accepted.use_for(grant) == use and accepted.genres == ()

    def admit(identity):
        return Admission(learning_path.catalog_access(current(identity), supplied), 1, 1)

    with Database(tmp_path / "read.db", subject=grant.subject, book_id="learning_" + ID) as db:
        reads = from_library(db, raw, search, encoder, access=admit)
        assert reads.permit == accepted and not reads.history()
        with pytest.raises(RightsError, match="changed_admission"):
            from_library(db, raw, search, encoder, access=lambda _: Admission(permit, 1, 1))
        ledger.revoke(grant)
        with pytest.raises(RightsError, match="permission_inactive"):
            reads.history()
        with pytest.raises(RightsError, match="permission_inactive"):
            search.search(raw)
