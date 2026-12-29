"""D13. Actual book receipts, disclosure, approvals and writer packets. No model endpoints."""

from dataclasses import replace

import pytest

from novel.book import extract
from novel.bootstrap.dispatch import replay_gateway
from novel.core.rights import Receiver
from novel.gateway.approval import Approvals
from novel.gateway.dispatch import DispatchError
from novel.gateway.dispatch.authority import Authority
from novel.planning import chapter, ending
from novel.workflow import graph
from tests.flash import WRITER
from tests.test_commission_extract import GRANT, connect
from tests.test_commission_verify import transport
from tests.test_gateway_approval import ALLOW, REVIEWER
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_release_projection import PUBLIC
from tests.test_release_projection import released as released
from tests.test_titles import source as source

pytestmark = pytest.mark.offline
ROLES = {"W01": REVIEWER, "W04": WRITER, "P08": Receiver("P08", "deepseek", "cn", 0, False, False)}
TASK = {"给主笔的任务": PUBLIC}
PASS = {"条目": [ALLOW]}


@pytest.fixture
def assigned(released, planned):
    from novel.writing.release import Release

    worker, (_, case, _, _, _, _, _) = planned
    s = worker.adopt().actual
    approved = case[1].db.read(lambda c: chapter.results(c, s))
    return Release, case, s, approved


def prepare(assigned, replay=None, **overrides):
    api, case, s, _ = assigned
    cfg, svc, store, _ = case
    if replay is None:
        replay, _ = connect(extract, case)
    gw = replay_gateway(
        cfg, svc, Authority(lambda *_: GRANT), approval=Approvals(svc), replay=replay
    )
    return api(gw, store, ROLES, s, **overrides)


def send(assigned, card, answer):
    run = prepare(assigned)
    req = run.job()
    assert req.request == run.job().request
    assert req.schema.key.card == card and not req.tools and req.chapter == 1
    frozen = run.gateway.prepare(req).frozen
    replay, _ = transport(assigned[1], req.step, frozen, answer)
    worker = prepare(assigned, replay)
    worker.execute()
    replay.finish()
    return worker


def test_case_D13_actual_send_approval_for_frozen_target(assigned):
    _, (_, svc, _, _), s, p = assigned
    run = prepare(assigned)
    assert run.status() == "P08"
    job = run.job()
    visible = "".join(b.text for b in job.blocks)
    assert all(
        secret not in visible
        for secret in ("船主等着结账", "outline.txt", "实体1", "M1", "候选材料号")
    )
    assert job.schema.key.card == "P08" and job.external is None
    worker = send(assigned, "P08", TASK)
    assert worker.status() == "W01"
    with pytest.raises((ValueError, DispatchError)):
        worker.draft()
    review = worker.job()
    assert len(review.review_items) == 1
    target, packet = review.review_items[0]
    assert target.reviewer == REVIEWER and target.stream
    assert "船主等着结账" in review.blocks[5].text
    assert PUBLIC in packet.compiled.user and "船主等着结账" not in packet.compiled.user
    assert packet.compiled.manifest[-1].text == "沈禾持有原账册。"
    assert "外部范例" not in packet.compiled.user
    send(assigned, "W01", PASS)
    resumed = prepare(assigned)
    draft = resumed.draft()
    assert resumed.status() == "W04" and draft.fingerprint == packet.frozen.fingerprint
    assert draft.scene.required == PUBLIC and not draft.job.tools
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == s
    assert svc.db.read(lambda c: ending.active(c, s, p.permit)).chapter == 1
    altered = replace(
        draft.job,
        blocks=tuple(
            replace(b, text=b.text.replace("沈禾", "沈大人")) if b.slot == "任务" else b
            for b in draft.job.blocks
        ),
    )
    with pytest.raises(DispatchError):
        resumed.gateway.approval.require(altered, resumed.gateway.prepare(altered))
    svc.db.write(lambda c: ending.revoke(c, s, p.permit))
    with pytest.raises(ValueError):
        resumed.draft()


def test_case_D13_missing_material_reopens_only_existing_authorized_scope(assigned):
    msg = dict(材料不足=True, 缺项=["持有人原句"])
    first = send(assigned, "P08", msg)
    assert first.status() == "read"
    with pytest.raises(ValueError):
        first.draft()
    first.reread()
    assert prepare(assigned).status() == "P08"
    second = send(assigned, "P08", msg)
    assert second.status() == "replan"
    svc = assigned[1][1]
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM tasks WHERE kind='write'").fetchone())


def test_case_D13_mixed_output_no_draft(assigned):
    with pytest.raises(DispatchError):
        send(assigned, "P08", dict(TASK, 材料不足=True, 缺项=["持有人"]))
    svc = assigned[1][1]
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM send_reviews").fetchone())


def test_case_D13_denied_writer_can_never_borrow_a_decision(assigned):
    worker = send(assigned, "P08", TASK)
    job = worker.job()
    limits = job.blocks[4].text.splitlines()[0]
    decision = dict(
        范围="件1",
        决定="需补证",
        原句=[],
        依据=[dict(材料别号="限制", 段号=1, 引句=limits)],
        最小处置="现场补足依据",
        复查条件="能辨明交接人",
    )
    other = send(assigned, "W01", dict(条目=[decision]))
    assert other.status() == "read"
    with pytest.raises((ValueError, DispatchError)):
        other.draft()
    target, packet = job.review_items[0]
    with pytest.raises(DispatchError):
        worker.gateway.approval.require(target, packet)
    other.reread()
    assert send(assigned, "P08", TASK).status() == "W01"
    with pytest.raises((ValueError, DispatchError)):
        prepare(assigned).draft()


def test_case_D13_recover_accepted_assignment_after_interrupted_write(assigned, monkeypatch):
    cls, (_, svc, _, clock), s, _ = assigned
    original = cls._save

    def crash(self, p, row):
        def fail(*args):
            original(self, p, row)(*args)
            raise RuntimeError("after_plan")

        return fail

    with monkeypatch.context() as m:
        m.setattr(cls, "_save", crash)
        with pytest.raises(RuntimeError, match="after_plan"):
            send(assigned, "P08", TASK)
    clock.seconds += 91
    resumed = prepare(assigned)
    resumed.execute()
    assert resumed.status() == "W01"
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == s
    assert (
        svc.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM dispatch_replies JOIN release_steps USING(book_id,task_id)"
            ).fetchone()[0]
        )
        == 1
    )


def test_case_D13_revoke_after_approval_before_dispatch(assigned):
    _, (_, svc, _, _), s, p = assigned
    send(assigned, "P08", TASK)
    r = send(assigned, "W01", PASS)
    d = r.draft()
    lease = r._claim(d.job.request.task_id)
    svc.db.write(lambda c: ending.revoke(c, s, p.permit))
    with pytest.raises(DispatchError):
        d.submit(r.writing, lease)
    assert not svc.latest(d.job.request.task_id)


def test_case_D13_after_second_denial_new_plan_can_write(assigned):
    for n in (1, 2):
        w = send(assigned, "P08", TASK)
        q = w.job()
        proof = q.blocks[4].text.splitlines()[0]
        d = dict(
            范围="件1",
            决定="需补证",
            原句=[],
            依据=[dict(材料别号="限制", 段号=1, 引句=proof)],
            最小处置="现场补证",
            复查条件="再核",
        )
        denied = send(assigned, "W01", dict(条目=[d]))
        if n == 1:
            denied.reread()
    assert denied.status() == "replan"
    assert not denied.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM tasks WHERE kind='write' AND state NOT IN ('done','stale')"
        ).fetchone()
    )


def test_case_D13_rejected_transport_needs_new_approval_and_attempt(assigned):
    from datetime import timedelta

    _, (_, svc, _, clock), _, _ = assigned
    send(assigned, "P08", TASK)
    r = send(assigned, "W01", PASS)
    d = r.draft()
    i = d.job.request.task_id
    lease = r._claim(i)
    until = clock.utc_now() + timedelta(seconds=5)
    call = svc.begin(lease, d.fingerprint, d.fingerprint, "replay", until)
    svc.reject(lease, call)
    svc.wait(lease, "backoff", until)
    clock.seconds += 6
    fresh = prepare(assigned)
    assert fresh.status() == "refresh"
    with pytest.raises(DispatchError):
        fresh.draft()
    fresh.refresh()
    assert fresh.status() == "W01"
    assert fresh.job().review_items[0][0].attempt == 2
    new = send(assigned, "W01", PASS).draft()
    assert new.job.attempt == 2 and new.fingerprint != d.fingerprint
    assert new.scene == d.scene
    assert svc.latest(i).state == "rejected"
    assert (
        svc.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM send_reviews WHERE target_task=?", (i,)
            ).fetchone()[0]
        )
        == 2
    )
