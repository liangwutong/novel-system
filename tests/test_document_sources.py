"""Commission mappings survive reopening without parsing attachments again."""

from types import SimpleNamespace

import pytest

from novel.core.material import Domain, Kind, MaterialError, Source
from novel.storage.sqlite.sources import load, register
from tests.test_sources import BOOK, SOURCE
from tests.test_sources import book as book
from tests.test_sources import store as store

pytestmark = pytest.mark.offline


def test_case_U04_cell_mapping_and_reopen(book, store):
    doc = SimpleNamespace(
        original=b"source-bytes",
        text="卷一\n不许渡河。".encode(),
        extractor="docx-v1",
        locations=("h:1", "cell:2:2"),
    )
    refs = store.put(SOURCE, Kind.ORIGINAL, doc.original), store.put(SOURCE, Kind.TEXT, doc.text)
    with pytest.raises(MaterialError):
        register(book, store, *refs)
    result = register(book, store, *refs, document=doc)
    assert load(book, store, SOURCE) == result
    assert result.paragraphs[1].location == "cell:2:2"
    assert result.excerpt(2, 0, 2, 4).quote == "不许渡河"
    doc.locations = ("h:1", "cell:2:1")
    with pytest.raises(MaterialError):
        register(book, store, *refs, document=doc)
    doc.original = b"mismatch"
    with pytest.raises(MaterialError):
        register(book, store, *refs, document=doc)


def test_case_U04_new_extractor_never_applies_to_final(book, store):
    doc = SimpleNamespace(
        original=b"source-bytes", text=b"other", extractor="pdf-v1", locations=("page:1",)
    )
    final = Source(Domain.FINAL, BOOK, 3, 1)
    with pytest.raises(MaterialError):
        register(
            book,
            store,
            store.put(final, Kind.ORIGINAL, doc.original),
            store.put(final, Kind.TEXT, doc.text),
            document=doc,
        )
