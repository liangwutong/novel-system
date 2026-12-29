"""N08. Two private review audiences with mandatory W01 and no extra material."""

from types import SimpleNamespace

import pytest

from novel.gateway.approval import _audience
from novel.gateway.dispatch import DispatchError, _review_required
from novel.prompts import RoundKey

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("key", [RoundKey("W06"), RoundKey("W05", "revision")])
def test_case_N08_reader_does_not_inherit_writer_or_other_readers(key):
    job = SimpleNamespace(
        request=SimpleNamespace(book_id="书"),
        schema=SimpleNamespace(key=key),
        purpose="review",
        tools=(),
        external=None,
        stream=False,
    )
    assert _review_required(job)
    assert _audience(job) == key.card
    for field, value in [
        ("purpose", "writer"),
        ("tools", ("回读原段",)),
        ("external", True),
        ("stream", True),
    ]:
        with pytest.raises(DispatchError):
            _review_required(SimpleNamespace(**(vars(job) | {field: value})))
