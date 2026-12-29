"""E05. Recovery must distinguish nonacceptance, lost acknowledgement and partial prose."""

from datetime import timedelta

import pytest

from novel.core.runtime import Phase
from novel.gateway.dispatch import DispatchError
from novel.planning import ending
from novel.workflow import graph
from tests.test_revise_flow import amend, approve, flow, judged, send_text, transport
from tests.test_revise_flow import approved as approved
from tests.test_revise_flow import assigned as assigned
from tests.test_revise_flow import base as base
from tests.test_revise_flow import comparison_for as comparison_for
from tests.test_revise_flow import end as end
from tests.test_revise_flow import fixture as fixture
from tests.test_revise_flow import library as library
from tests.test_revise_flow import opened as opened
from tests.test_revise_flow import planned as planned
from tests.test_revise_flow import ready as ready
from tests.test_revise_flow import released as released
from tests.test_revise_flow import source as source
from tests.test_revise_writer import tape

pytestmark = pytest.mark.offline


@pytest.fixture
def scheduled(approved, library):
    result = judged(approved, library)
    assert amend(approved, result).schedule() == "W01"
    return result


def test_case_E05_rejected_wire_gets_new_approval_on_same_turn(approved, scheduled):
    _, (_, svc, _, clock), _, _ = approved
    first = approve(approved, scheduled)
    run = amend(approved, scheduled)
    task = run.job().request.task_id
    owner = run._claim(task)
    until = clock.utc_now() + timedelta(seconds=3)
    h = first.frozen.fingerprint
    physical = svc.begin(owner, h, h, "replay", until)
    svc.reject(owner, physical)
    svc.wait(owner, "backoff", until)
    clock.seconds += 4
    fresh = amend(approved, scheduled)
    assert fresh.status() == "refresh"
    fresh.execute()
    assert amend(approved, scheduled).schedule() == "W01"
    second = approve(approved, scheduled)
    assert second.frozen.fingerprint != h
    job = amend(approved, scheduled).job()
    assert job.attempt == 2 and job.request.task_id == task
    send_text(approved, scheduled, second, flow.DONE)
    latest = amend(approved, scheduled).execute()
    assert latest.revision == scheduled[1].candidate.revision + 1 and latest.text == flow.DONE
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM candidate_repairs").fetchone()[0])
        == 1
    )


@pytest.mark.parametrize("reason", ["denied", "revoked", "permit"])
def test_case_E05_failed_approval_retires_scheduled_target(approved, scheduled, reason):
    _, (_, svc, _, _), snapshot, plan = approved
    run = amend(approved, scheduled)
    job = run.job()
    task = job.review_items[0][0].request.task_id
    if reason == "denied":
        answer = dict(
            范围="件1",
            决定="需补证",
            原句=[],
            依据=[dict(材料别号="限制", 段号=1, 引句=job.blocks[4].text.splitlines()[0])],
            最小处置="重核通过条件中的交付对象",
            复查条件="能辨明交接人",
        )
        replay, _ = transport(
            approved[1], job.step, run.release.gateway.prepare(job).frozen, dict(条目=[answer])
        )
        amend(approved, scheduled, replay).execute()
        replay.finish()
    else:
        packet = approve(approved, scheduled)
        if reason == "revoked":
            run.release.gateway.approval.revoke(packet.frozen.fingerprint)
        else:
            run._claim(task)
            svc.db.write(lambda c: ending.revoke(c, snapshot, plan.permit))
    restored = amend(approved, scheduled)
    assert restored.status() == "paused"
    with pytest.raises(ValueError):
        restored.execute()
    assert svc.latest(task) is None
    assert svc.db.read(lambda c: graph.current(c, svc.book, task)["state"]) == "stale"
    assert not svc.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM tasks WHERE acceptance='V04' AND state!='stale'"
        ).fetchone()
    )


def test_case_E05_fragment_is_never_a_repeatable_or_assemblable_patch(approved, scheduled):
    packet = approve(approved, scheduled)
    replay = tape(approved, packet, "许川才刚", "length")
    run = amend(approved, scheduled, replay)
    task = run.job().request.task_id
    with pytest.raises(DispatchError, match="truncated"):
        run.execute()
    replay.finish()
    restored = amend(approved, scheduled)
    assert (
        restored.status() == "paused" and restored.release.service.latest(task).state == "fragment"
    )
    with pytest.raises(ValueError):
        restored.execute()
    assert (
        restored.db.read(
            lambda c: c.execute("SELECT count(*) FROM candidate_handoffs").fetchone()[0]
        )
        == 1
    )


@pytest.mark.parametrize("phase", [Phase.BEFORE_RECEIVE, Phase.AFTER_SEND])
def test_case_E05_recover_only_recorded_response_without_resending(approved, scheduled, phase):
    packet = approve(approved, scheduled)
    _, (_, svc, _, clock), _, _ = approved
    task = amend(approved, scheduled).job().request.task_id

    def stop(event):
        if event.phase == phase:
            raise RuntimeError("interrupted")

    clock.pause = stop
    with pytest.raises(RuntimeError, match="interrupted"):
        send_text(approved, scheduled, packet, flow.DONE)
    clock.pause = lambda *_: None
    clock.seconds += 91
    assert svc.latest(task).state == "unknown"
    fresh = amend(approved, scheduled)
    if phase == Phase.AFTER_SEND:
        assert fresh.status() == "reconcile"
        with pytest.raises(ValueError):
            fresh.execute()
    else:
        assert fresh.status() == "V04"
        fresh.execute()
        assert fresh.status() == "assemble" and fresh.execute().text == flow.DONE
    assert svc.latest(task).attempt == 1
