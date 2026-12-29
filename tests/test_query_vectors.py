"""G05. Reuse query vectors only inside one lookup, never its access decisions."""

from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from novel.core.rights import RightsError
from novel.library.index import Index, IndexRef, Lexicon
from novel.library.read.binding import _Focus
from novel.library.retrieve import Retriever
from tests.test_library_read import service, w

pytestmark = pytest.mark.offline


def test_case_G05_query_vectors_per_lookup(tmp_path):
    with service(tmp_path, gap=True) as (reads, book):
        access = reads.permit
        grant = book.grant
        encoded, checked, searched = [], [], []

        def encode(texts):
            encoded.extend(texts)
            return ((1.0,) + (0.0,) * 1023,)

        encoder = SimpleNamespace(version="2" * 64, encode=encode)
        lexicon = Lexicon(())
        ref = IndexRef(
            grant.catalog,
            grant.fingerprint,
            "1" * 64,
            grant.purpose,
            access.use.mode.value,
            encoder.version,
            lexicon.version,
            w(1, 6),
            6,
        )
        edition = SimpleNamespace(catalog=book.edition.catalog)
        selected = {s.selection.bounds: s.selection for s in access.sources}

        def resolve(version, name, revision, use, bounds):
            checked.append(bounds)
            book.ledger.require_active((grant,))
            return SimpleNamespace(edition=edition, selection=selected[bounds])

        def search(use, selection, index, kind, limit, **options):
            if "vector" in options:
                searched.append((selection.bounds, kind))
            return ()

        db = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=ref.values))
        index = Index(lambda: nullcontext(db), SimpleNamespace(resolve=resolve), encoder, lexicon)
        index._search = search
        publication = SimpleNamespace(current=lambda *_: SimpleNamespace(indexes=(ref,)))
        evidence = SimpleNamespace(read=lambda *_: ())
        lookup = Retriever(index, evidence, publication, lambda _: access)
        question = reads.question
        query = [question.眼前写法, question.关系与处境]
        for repeat in (1, 2):
            lookup.search(reads.raw)
            assert Counter(encoded) == Counter(query * repeat)
            # One source resolution and five independent index checks for each approved window.
            assert Counter(checked) == {bounds: 6 * repeat for bounds in selected}
            assert Counter(searched) == {
                (bounds, kind): repeat
                for bounds in selected
                for kind in ("original", "event", "scene", "description")
            }

        encoded.clear()
        lookup.index = _Focus(index, "再问一次")
        lookup.search(reads.raw)
        assert Counter(encoded) == Counter(["再问一次", query[1] + "\n再问一次"])

        def changed(texts):
            encoder.version = "4" * 64
            return encode(texts)

        encoder.encode = changed
        with pytest.raises(RightsError, match="index_version"):
            lookup.search(reads.raw)
        encoder.version, encoder.encode = ref.encoder, encode

        def revoke(use, selection):
            if selection.bounds == w(4, 6):
                book.ledger.revoke(grant)
            return ()

        evidence.read = revoke
        searched.clear()
        with pytest.raises(RightsError):
            lookup.search(reads.raw)
        assert len(searched) == 4 and all(bounds == w(1, 3) for bounds, _ in searched)
