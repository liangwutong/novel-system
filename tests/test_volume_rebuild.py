"""D10. Only a live chapter planning root can consume a volume position."""

import pytest

from novel.planning import volume
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


def test_case_D10_terminal_dispatch_cannot_skip_reclosing(end):
    _, (_, svc, _, _), _, head, position = end
    fresh = svc.db.read(lambda c: volume.next_chapter(c, head, 1))
    assert fresh.task == position.task and fresh.start_receipt == position.start_receipt
    assert (
        svc.db.write(
            lambda c: (
                c.execute(
                    "UPDATE tasks SET acceptance='P07' WHERE task_id=?", (position.task,)
                ).rowcount
            )
        )
        == 1
    )
    with pytest.raises(ValueError, match="not_dispatched"):
        svc.db.read(lambda c: volume.next_chapter(c, head, 1))
