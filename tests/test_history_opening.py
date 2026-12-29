"""H01 consumes an actual D06 receipt and later reads only locked chapters."""

import pytest

from novel.core.material import Status
from novel.workflow import graph
from tests.test_history_search import lock
from tests.test_opening_memory import api as api
from tests.test_opening_memory import prepared as prepared
from tests.test_opening_memory import ready as ready
from tests.test_opening_memory import source as source

pytestmark = pytest.mark.offline


def test_case_H01_published_commission_never_enters_full_text_and_old_scope_expires(prepared):
    from novel.memory.opening import Opening
    from novel.memory.search import Query, Search, View

    (_, service, store, _), gateway = prepared
    opened = Opening(service, store).publish()
    (task,) = opened.successors
    view = View(opened.actual, task, "P01", 0, None)
    search = Search(service.db, store, lambda c, t: view)
    assert search.ask(task, Query("柳荫")).status == Status.EMPTY
    snap = lock(gateway.committer, store, 1, "沈禾在檐下等人。\n她不肯进屋。")
    assert search.ask(task, Query("沈禾")).status == Status.DENIED

    def add(c):
        graph.create(c, service.book, "prepare1", snap.snapshot_id)
        graph.add(
            c,
            service.book,
            "prepare1",
            (graph.Task(task + 1, "prepare", snap.snapshot_id, "街口", "P07"),),
        )

    service.db.write(add)
    view = View(snap, task + 1, "P07", 1, None)
    result = search.ask(task + 1, Query("沈禾"))
    assert result.status == Status.OK and result.hits[0].citation.quote == "沈禾在檐下等人。"
    assert all("柳荫" not in hit.citation.quote for hit in result.hits)
    view = View(snap, task + 1, "P07", 1, None, allowed=())
    assert search.ask(task + 1, Query("沈禾")).status == Status.EMPTY
    search.close()
