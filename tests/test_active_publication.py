"""G04. Use a real current-plan G03 result, keeping its original grant through retrieval."""

from dataclasses import replace
from functools import partial
from hashlib import sha256

import pytest

from novel.core.rights import RightsError
from novel.library.retrieve import Access, Source
from novel.library.rights import Builder
from novel.prompts.routes import FLASH, PRO
from ops.learning_path import publish, retriever
from ops.library import database
from tests import test_library_publish as source
from tests.test_active_library import native_tapes as native_tapes
from tests.test_library_retrieve import ID, TEXT, TOKEN, query

pytestmark = pytest.mark.offline
book, encoder = source.book, source.encoder


def test_case_G04_active_publish_and_query_separate_connections(book):
    _, _, public, use, section, prepared, result, recipe, approve, index, _ = book
    grant = section.grant
    roles = set()

    def connect(role):
        roles.add(role)
        return database(role)

    build = partial(
        publish,
        prepared,
        grant,
        store=(Builder(partial(connect, "stage")), approve, index.library),
        encoder=index.encoder,
        recipe=replace(recipe, models=(FLASH, PRO)),
        database=connect,
    )
    with pytest.raises(RightsError, match="wrong_edition"):
        build(replace(result, stamp="0" * 64))
    assert not roles and public.current(use, grant) is None
    ready = build(result)
    assert roles == {"stage", "publish"} and ready == public.current(use, grant)
    assert ready.stamp == result.stamp and ready.version == prepared.version
    from ops.encoder import lexical

    current = next(ref for ref in ready.indexes if ref.mode == use.mode.value)
    stale = replace(current, encoder=lexical.Encoder.version)
    with pytest.raises(RightsError, match="index_version"):
        index.semantic(use, section, stale, "渡牌")
    roles.clear()
    raw = query()
    identity = sha256(raw).hexdigest()
    acl = Access(ID, TOKEN, use, (Source(section),))
    search = retriever(
        index.library, index.encoder, lambda key: acl if key == identity else None, database=connect
    )
    with pytest.raises(RightsError, match="unapproved_question"):
        search.search(query("南门"))
    assert not roles
    recalled = search.search(raw)
    assert (
        roles == {"query"}
        and {"keyword", "original", "situation", "links"} <= recalled.lanes.keys()
    )
    (hit,) = recalled.lanes["keyword"]
    assert hit.batch == ready.batch and tuple(step.quote for step in hit.steps) == TEXT
    assert any("cause:2>4:reverse" in c.paths for c in recalled.lanes["links"])
