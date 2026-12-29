"""Reopen only what reached W04. History is not authority to send from a finished root."""

import json
from dataclasses import replace

import pytest

from novel.memory import opening
from novel.workflow import graph
from tests import test_draft as draft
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
from tests.test_release import prepare

pytestmark = pytest.mark.offline


def test_case_D13_completed_root_can_restore_only_its_own_frozen_input(approved):
    run = prepare(approved)
    before = run.draft()
    _, (_, svc, _, _), s, plan = approved
    with pytest.raises(ValueError, match="missing_history"):
        svc.db.read(lambda c: run.restore(c, plan.task))
    selected = draft.write(approved, draft.PROSE)
    fresh = prepare(approved)
    with pytest.raises(ValueError, match="unapproved_scene"):
        fresh.status()
    assert svc.db.read(lambda c: opening.writer(c, s, opening.Scene(plan.task, (1,)))) == ()
    old, view, row, key = svc.db.read(lambda c: fresh.restore(c, plan.task))
    original = fresh._draft(old, view, row)
    assert original.fingerprint == before.fingerprint == selected.manifest["calls"][0]["packet"]
    assert (
        fresh.writing.prepare(original.job).compiled.user
        == run.writing.prepare(before.job).compiled.user
    )
    assert key == selected.manifest["context"]
    assert svc.db.read(lambda c: graph.current(c, s.book_id, plan.task)["state"]) == "done"
    with pytest.raises(ValueError, match="missing_history"):
        svc.db.read(lambda c: fresh.restore(c, plan.task + 1))
    wrong = prepare(approved, listener="另一个人")
    with pytest.raises(ValueError, match="changed_projection"):
        svc.db.read(lambda c: wrong.restore(c, plan.task))
    assert fresh.gateway.approval.revoke(original.fingerprint) == 1
    with pytest.raises(ValueError, match="changed_history"):
        svc.db.read(lambda c: fresh.restore(c, plan.task))
    fresh.snapshot = replace(s, snapshot_id="错版")
    with pytest.raises(ValueError):
        svc.db.read(lambda c: fresh.restore(c, plan.task))


def test_case_D13_restore_rejects_history_changed_after_handoff(approved):
    obj = draft.write(approved, draft.PROSE)
    run = prepare(approved)
    changed = json.dumps(dict(obj.manifest, assignment="a" * 64))
    run.db.write(
        lambda c: (
            c.execute(
                "UPDATE candidate_handoffs SET manifest=? WHERE parent=?", (changed, obj.parent)
            ).rowcount
        )
    )
    with pytest.raises(ValueError, match="changed_history"):
        run.db.read(lambda c: run.restore(c, obj.parent))
