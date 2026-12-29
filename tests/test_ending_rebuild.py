"""D11. Revoking the terminal permit also fences pending targeted rewrites."""

import pytest

from novel.planning import chapter, ending
from novel.workflow import graph
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(("kind", "role"), [("write", "V04"), ("check", "F04")])
def test_case_D11_revoke_stops_old_rewrite_or_final_audit(planned, kind, role):
    worker, (_, (_, svc, _, _), *_) = planned
    s = worker.adopt().actual

    def revoke(c):
        plan = chapter.results(c, s)
        task = c.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0]
        graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(task, kind, s.snapshot_id, "候选复核", role, chapter=plan.chapter),),
        )
        ending.revoke(c, s, plan.permit)
        row = graph.current(c, svc.book, task)
        return row["state"], row["reason"]

    assert svc.db.write(revoke) == ("stale", "terminal_revoked")
