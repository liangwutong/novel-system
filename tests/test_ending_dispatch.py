"""Invalidating a terminal plan keeps the original source but stops dependent deliveries."""

import pytest

from novel.planning import ending
from novel.workflow import graph
from tests.test_draft import PROSE, write
from tests.test_draft import approved as approved
from tests.test_draft import assigned as assigned
from tests.test_draft import base as base
from tests.test_draft import comparison_for as comparison_for
from tests.test_draft import end as end
from tests.test_draft import fixture as fixture
from tests.test_draft import opened as opened
from tests.test_draft import planned as planned
from tests.test_draft import ready as ready
from tests.test_draft import released as released
from tests.test_draft import source as source
from tests.test_questions import stage as stage

pytestmark = pytest.mark.offline


def test_case_D14_handoff_records_actual_public_view_and_time(approved):
    _, (_, svc, _, _), s, plan = approved
    write(approved, PROSE)
    from tests.test_draft import start

    draft = start(approved).result()
    (call,) = draft.manifest["calls"]
    assert (call["viewpoint"], call["moment"]) == ("沈禾", 0)
    svc.db.write(lambda c: ending.revoke(c, s, plan.permit))
    for task in (draft.extract_task, draft.comparison_task):
        assert svc.db.read(lambda c, n=task: graph.current(c, svc.book, n)["state"]) == "stale"
    assert svc.db.read(lambda c: graph.current(c, svc.book, draft.writer)["state"]) == "done"


def test_case_D11_revoke_pending_question_also_invalidates_held_execution(stage, assigned):
    q, run, job, lease, data = stage
    batch = q.freeze(run.gateway, job, lease, data)
    svc = run.gateway.service
    svc.db.write(lambda c: ending.revoke(c, assigned[2], assigned[3].permit))
    for task in (
        job.request.task_id,
        batch.decision.request.task_id,
        job.review_items[0][0].request.task_id,
    ):
        row = svc.db.read(lambda c, n=task: graph.current(c, svc.book, n))
        assert (row["state"], row["reason"]) == ("stale", "terminal_revoked")
