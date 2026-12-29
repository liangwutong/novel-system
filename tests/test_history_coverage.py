"""H01. Complete coverage is distinct from a ranked sample or an old task's permission."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from tests.test_history_search import book as book
from tests.test_history_search import first as first
from tests.test_history_search import history as history

pytestmark = pytest.mark.offline


def test_case_H01_recheck_scoped_coverage_not_top_three_or_clipped(history, book):
    from novel.memory import search as h

    store, active, permit = history(["甲开门。\n乙问好。\n丙接信。\n丁关门。"], role="P08")
    active[0] = replace(
        active[0], day=4, allowed=tuple(h.Visible((1, n), 1, 1) for n in range(1, 5))
    )
    service = h.Search(book.db, store, permit)
    hits = service.cover(77, 1, 1, 4)
    assert [h.citation.quote for h in hits] == ["甲开门。", "乙问好。", "丙接信。", "丁关门。"]
    old = book.db.read(lambda c: service.view(c, 77))
    assert book.db.read(lambda c: service.reopen(c, old, (1, 3))) == hits[2].citation
    for last in ((), (h.Visible((1, 4), 1, 1, 0, 2),), (h.Visible((1, 4), 1, 8),)):
        active[0] = replace(old, allowed=(*old.allowed[:3], *last))
        with pytest.raises(MaterialError):
            service.cover(77, 1, 1, 4)
        with pytest.raises(MaterialError):
            book.db.read(lambda c: service.reopen(c, old, (1, 4)))
    with pytest.raises(MaterialError):
        service.cover(77, 2, 1, 1)
