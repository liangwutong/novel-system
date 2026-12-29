"""G07 history: reopen only authorized editions and never replenish a request."""

import pytest

from novel.core.rights import RightsError
from tests.test_library_read import TEXT, quotes, service, w

pytestmark = pytest.mark.offline


def test_case_G07_signed_history_preserves_first_view_and_rechecks_each_source(tmp_path):
    with service(tmp_path) as (books, b):
        first = books.find()
        ref = first.pages[0].ref
        books.expand(ref, (w(3),), "应答")
        books.find("付清", (ref,))
        a, z, empty = b.reopen().history()
        assert a == first and quotes(z) == [TEXT[0], TEXT[2]]
        assert z.expansions == 1 and not z.stopped
        assert empty.stopped and not empty.pages and empty.queries == 0
        assert books.current() == empty and len(b.calls) == 2
        b.ledger.revoke(b.grant)
        with pytest.raises(RightsError):
            books.history()
