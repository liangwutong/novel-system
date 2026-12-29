"""One approved anonymous query, separately issued publication projects."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.core.rights import Action, RightsError, Selection
from novel.library.retrieve import ProjectSource, Source
from ops.library import formal
from tests.test_library_read import service

pytestmark = pytest.mark.offline


def test_case_G07_published_books_do_not_borrow_each_others_scope(tmp_path, monkeypatch):
    with service(tmp_path) as (initial, box):
        base = initial.permit
        first = base.sources[0]
        g = first.selection.grant
        other = replace(g, catalog="1" * 64, name="独立版", project="书二")
        secondary = replace(base.use, project=other.project)
        second = ProjectSource(Selection(other, first.selection.bounds), use=secondary)
        access = replace(base, sources=(first, second))
        assert access.use_for(g) == base.use and access.use_for(other) == secondary
        for bad in (
            Source(second.selection),
            replace(second, use=base.use),
            replace(second, use=replace(secondary, subject="乙")),
            replace(second, use=replace(secondary, mode=Action.COMPARE)),
        ):
            with pytest.raises(RightsError):
                replace(access, sources=(first, bad)).use_for(other)
        seen = []

        @contextmanager
        def opening(scope, project, now):
            def resolve(catalog, name, rev, use, bounds):
                seen.append((catalog, project))
                return SimpleNamespace(
                    selection=Selection(other if project == other.project else g, bounds)
                )

            yield SimpleNamespace(resolve=resolve, reader=lambda *a, **k: project), "db"

        monkeypatch.setattr(formal, "query", opening)
        with formal.queries(None, access, lambda: None) as (lib, db):
            for s in (first, second):
                grant = s.selection.grant
                use = access.use_for(grant)
                lib.resolve(grant.catalog, grant.name, grant.revision, use, s.selection.bounds)
                assert lib.reader(use, (s.selection,)) == grant.project
            assert seen == [(g.catalog, g.project), (other.catalog, other.project)]
            with pytest.raises(RightsError):
                lib.reader(base.use, (first.selection, second.selection))
            with pytest.raises(RightsError):
                lib.resolve(
                    other.catalog, other.name, other.revision, base.use, second.selection.bounds
                )
