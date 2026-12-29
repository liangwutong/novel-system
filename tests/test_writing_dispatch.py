"""J03 only. Use actual W03/T11/J01, no external calls or manufactured decisions."""

import pytest

from novel.storage.commit import Conflict, pending
from novel.workflow import graph
from tests import test_decision as data
from tests.test_decision import opened_decision as opened_decision
from tests.test_gateway_approval import claim
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as base  # noqa: F401
from tests.test_planning_chapter_bridge import planned as planned
from tests.test_planning_ending import end as end
from tests.test_planning_volume import opened as opened
from tests.test_questions import stage as stage
from tests.test_release import assigned as assigned
from tests.test_release_projection import released as released
from tests.test_titles import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def setup(opened_decision, assigned):
    from novel.writing import dispatch

    d, batch, _ = opened_decision
    grant = [dispatch.Grant("a" * 64)]

    def prepare(value):
        replay, gw = data.transport(assigned, 1, d.packet, value)
        return dispatch.Dispatch(gw, batch, lambda c: grant[0]), replay

    return dispatch, prepare, d, batch, grant


def test_case_J03_direct_reuses_approved_writer_without_reservation(setup):
    _, prepare, d, _, _ = setup
    work, replay = prepare({"决定": "可以执笔"})
    receipt = work.submit(claim(d.gateway, d.job.request.task_id))
    replay.finish()
    item = work.current()
    assert item.action == "可以执笔" and item.question_id is None
    assert item.task is None and item.status == "closed"
    assert receipt == work.receipt()
    db = d.gateway.service.db
    assert (
        db.read(lambda c: graph.current(c, d.job.request.book_id, d.mapping.writer)["state"])
        == "ready"
    )
    assert not [x for x in pending(db) if x.kind == "writing_operation"]


def states(work):
    return work.db.read(
        lambda c: dict(
            c.execute(
                """SELECT question_id,disposition FROM question_entries
         WHERE book_id=? AND request_id=? AND ordinal IS NOT NULL""",
                work.ids,
            )
        )
    )


def test_case_J03_restart_after_reply_and_receipt_and_result(setup, assigned, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from novel.core.runtime import Phase, Runtime

    api, prepare, d, batch, _ = setup
    work, replay = prepare(data.recall(batch.items[2]))
    lease = claim(d.gateway, d.job.request.task_id)
    clock = assigned[1][3]
    old = Runtime.hit

    def stop(rt, phase, key, attempt=1):
        if key.operation == "dispatch" and phase == target:
            raise InterruptedError
        old(rt, phase, key, attempt)

    monkeypatch.setattr(Runtime, "hit", stop)
    target = Phase.AFTER_WRITE
    with pytest.raises(InterruptedError):
        work.submit(lease)
    replay.finish()
    assert work.receipt() is None and not work.current()
    assert (
        work.db.read(lambda c: c.execute("SELECT count(*) FROM writing_operations").fetchone()[0])
        == 0
    )
    clock.seconds += 91
    new_lease = claim(d.gateway, d.job.request.task_id)
    target = Phase.AFTER_COMMIT
    with pytest.raises(InterruptedError):
        work.submit(new_lease)
    target = None
    work = api.Dispatch(work.gateway, batch, work.authority)
    receipt = work.receipt()
    item = work.current()
    assert item.state == "reserved" and item.question_id == batch.items[2].question_id
    assert states(work)[batch.items[1].question_id] == "未采用"
    assert receipt.successors == (item.task,)
    ref = work.gateway.service.latest(d.job.request.task_id).result_ref

    def compete(reply):
        try:
            return work.submit(new_lease, reply_ref=reply)
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(compete, [ref, "c" * 64, ref])) == [
            receipt,
            "conflicting_decision",
            receipt,
        ]
    assert len([x for x in pending(work.db) if x.kind == "writing_operation"]) == 1
    owner = work.claim()
    assert work.current().state == "running"
    assert not [x for x in pending(work.db) if x.kind == "writing_operation"]
    evidence = "e" * 64
    result = work.collect(owner, evidence)
    assert result == work.collect(owner, evidence)
    assert work.current().state == "obtained"
    clock.seconds += 91
    restart = api.Dispatch(work.gateway, batch, work.authority)
    fresh = restart.claim()
    assert fresh.fence > owner.fence and restart.current().result_ref == evidence
    verdict = api.Verdict(
        "充分",
        related=(
            api.Finding(batch.items[0].question_id, "已解决", "2" * 64),
            api.Finding(batch.items[1].question_id, "已失效", "3" * 64),
        ),
    )
    with pytest.raises(Conflict, match="lost_execution"):
        restart.finish(owner, evidence, verdict)
    with pytest.raises(ValueError):
        restart.finish(fresh, "d" * 64, verdict)
    done = restart.finish(fresh, evidence, verdict)
    assert restart.finish(fresh, evidence, verdict) == done
    assert restart.current().status == "recheck"
    assert [states(restart)[i.question_id] for i in batch.items] == [
        "已解决",
        "已失效",
        "已解决",
        "未采用",
    ]
    assert (
        work.db.read(
            lambda c: c.execute("SELECT count(pool) FROM writing_operations").fetchone()[0]
        )
        == 1
    )


@pytest.mark.parametrize(
    ("outcome", "hard"), (("部分", False), ("无关", False), ("无命中", False), ("矛盾", True))
)
def test_case_J03_closure_without_proof_never_resolves_question(setup, outcome, hard):
    api, prepare, d, batch, _ = setup
    target = batch.items[2]
    work, replay = prepare(data.recall(target))
    work.submit(claim(d.gateway, d.job.request.task_id))
    replay.finish()
    owner = work.claim()
    work.collect(owner, "e" * 64)
    work.finish(owner, "e" * 64, api.Verdict(outcome))
    assert states(work)[target.question_id] == ("待复核" if hard else "未采用")
    assert work.current().status == ("held" if hard else "closed")
    writer = work.db.read(lambda c: graph.current(c, d.job.request.book_id, d.mapping.writer))
    assert writer["state"] == ("blocked" if hard else "ready")


def test_case_J03_whole_task_blocks_branch_and_permission_change_voids_outbox(setup):
    _, prepare, d, _, grant = setup
    work, replay = prepare(
        dict(
            决定="退回任务",
            目标问题号="本次任务",
            退回原因="缺少交接要求",
            依据=[data.citation("公开任务1", "亲手将原账册交给许川")],
        )
    )
    receipt = work.submit(claim(d.gateway, d.job.request.task_id))
    replay.finish()
    assert work.current().question_id is None and work.current().destination == "P07"
    assert set(states(work).values()) == {"未采用"}
    b = d.job.request.book_id
    assert work.db.read(lambda c: graph.current(c, b, d.mapping.writer)["state"]) == "blocked"
    grant[0] = None
    with pytest.raises(ValueError, match="writing_revoked"):
        work.claim()
    assert work.current() is None and work.receipt() == receipt
    assert not [x for x in pending(work.db) if x.kind == "writing_operation"]
    assert work.db.read(lambda c: graph.current(c, b, receipt.successors[0])["state"]) == "stale"
    assert (
        work.db.read(
            lambda c: c.execute(
                """SELECT count(*) FROM send_reviews WHERE
        target_task IN (?,?) AND NOT revoked""",
                (d.mapping.writer, d.job.request.task_id),
            ).fetchone()[0]
        )
        == 0
    )


def test_case_J03_changed_application_after_read_preserves_charge_not_rights(setup):
    api, prepare, d, batch, grant = setup
    style = batch.items[3]
    work, replay = prepare(
        dict(
            决定="请求范例",
            目标问题号=style.alias,
            原打算=style.effect,
            可变处=style.focus,
            阅读问题=style.question,
        )
    )
    work.submit(claim(d.gateway, d.job.request.task_id))
    replay.finish()
    owner = work.claim()
    work.collect(owner, "e" * 64)
    grant[0] = api.Grant("b" * 64)
    with pytest.raises(ValueError, match="inactive_operation"):
        work.finish(owner, "e" * 64, api.Verdict("充分"))
    assert work.current() is None
    assert (
        work.db.read(
            lambda c: c.execute("""SELECT count(*) FROM writing_operations
       WHERE state='stale' AND pool LIKE 'example/%' AND started IS NOT NULL AND result_ref IS NOT NULL""").fetchone()[0]
        )
        == 1
    )
    assert states(work)[style.question_id] == "已失效"


def test_case_J03_verified_prior_question_reuses_only_its_checked_reference(setup):
    api, prepare, d, batch, grant = setup
    target = batch.items[2]
    work, replay = prepare(data.recall(target))
    req = d.job.request
    b = req.book_id

    def previous(c):
        t = c.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0]
        graph.add(
            c,
            b,
            req.run_id,
            (
                graph.Task(
                    t, "check", req.expected.snapshot_id, "同题已核", "W02", chapter=d.job.chapter
                ),
            ),
        )
        graph.claim(c, b, t, d.gateway.service.runtime.clock.utc_now())
        graph.report(c, b, t, "7" * 64)
        graph.approve(c, b, t)
        return t

    t = work.db.write(previous)
    grant[0] = api.Grant(grant[0].proof, (api.Reuse(target.question_id, "补查前情", t, "7" * 64),))
    receipt = work.submit(claim(d.gateway, req.task_id))
    replay.finish()
    assert not receipt.successors and work.current().reused
    assert work.current().task == t and work.current().result_ref == "7" * 64
    assert (
        work.db.read(lambda c: c.execute("SELECT count(*) FROM writing_operations").fetchone()[0])
        == 0
    )
    with pytest.raises(ValueError, match="no_operation"):
        work.claim()
    work.invalidate()
    assert work.db.read(lambda c: graph.current(c, b, t)["state"]) == "done"


def test_case_J03_b04_adds_disclosure_and_cannot_reuse_old_body_approval(opened_decision, assigned):
    from dataclasses import replace

    from novel.gateway.dispatch import DispatchError
    from novel.writing.dispatch import Dispatch, Grant

    d, batch, job = opened_decision
    original = {"决定": "可以执笔"}
    replay, gw = data.transport(assigned, 1, d.packet, original, fenced=True)
    task = d.job.request.task_id

    def authority(c):
        return Grant("5" * 64)

    with pytest.raises(DispatchError, match="repair_required"):
        Dispatch(gw, batch, authority).submit(claim(gw, task))
    replay.finish()
    req = replace(job.request, task_id=task + 1, request_id="审批执笔修复")
    gw.service.db.write(
        lambda c: graph.add(
            c,
            req.book_id,
            req.run_id,
            (
                graph.Task(
                    req.task_id, "check", req.expected.snapshot_id, "格式修正重审", "W01", chapter=1
                ),
            ),
        )
    )
    review = d.correction_review(req, job)
    ((_, packet),) = review.job.review_items
    replay, gw = data.transport(assigned, 1, d.gateway.prepare(review.job), data.delivery.PASS)
    review.submit(gw, claim(gw, req.task_id))
    replay.finish()
    d.resume()
    replay, gw = data.transport(assigned, 2, packet, original)
    work = Dispatch(gw, batch, authority)
    receipt = work.submit(claim(gw, task), correction=True)
    replay.finish()
    assert work.current().status == "recheck" and work.receipt() == receipt
    assert (
        work.db.read(lambda c: graph.current(c, req.book_id, d.mapping.writer)["state"])
        == "blocked"
    )
    assert (
        work.db.read(lambda c: c.execute("SELECT packet FROM writing_decisions").fetchone()[0])
        == packet.frozen.fingerprint
    )


def test_case_J03_concurrent_handoff_of_one_logged_answer_rejects_opposite_before_commit(
    setup, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import sha256
    from threading import Barrier

    from novel.core.runtime import Phase, Runtime

    _, prepare, d, batch, _ = setup
    work, replay = prepare(data.recall(batch.items[1]))
    lease = claim(d.gateway, d.job.request.task_id)
    old = Runtime.hit

    def crash(rt, phase, key, attempt=1):
        if key.operation == "dispatch" and phase == Phase.AFTER_WRITE:
            raise InterruptedError
        old(rt, phase, key, attempt)

    monkeypatch.setattr(Runtime, "hit", crash)
    with pytest.raises(InterruptedError):
        work.submit(lease)
    replay.finish()
    monkeypatch.setattr(Runtime, "hit", old)
    assert work.receipt() is None
    start = Barrier(3)
    ref = work.gateway.service.latest(lease.task_id).result_ref
    conflict = sha256('{"决定":"可以执笔"}'.encode()).hexdigest()

    def consume(reply):
        start.wait(timeout=8)
        try:
            return work.submit(lease, reply_ref=reply)
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(3) as pool:
        a, b, c = pool.map(consume, [ref, conflict, ref])
    assert a == c == work.receipt() and b == "conflicting_decision"
    assert work.current().question_id == batch.items[1].question_id
    assert (
        work.db.read(lambda c: c.execute("SELECT count(*) FROM writing_operations").fetchone()[0])
        == 1
    )
