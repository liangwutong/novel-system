"""Execution authority, durable calls and crash recovery on the actual book database."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event

import pytest

from novel.bootstrap.config import load_config
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.material import RecordRef, Request, Versions
from novel.core.runtime import LogicalKey, Phase, Scope
from novel.storage.commit import Change, Committer, Conflict, Effect
from novel.storage.sqlite import Database

pytestmark = pytest.mark.offline
BOOK, RUN = "雾港", "run"
KEY = LogicalKey("雾港.task", "start", "root", "check", "main", 1)
REQ = Request(BOOK, RUN, 1, "verify", Versions(BOOK, "origin", 0, 0, 0, 0, 0, 0, 0), {})
NOW = datetime(2026, 12, 15, tzinfo=UTC)


class Clock:
    algorithm = "fixed-u07"

    def __init__(self, seconds=0):
        self.seconds = seconds
        self.arrivals = []
        self.pause = lambda event: None

    def utc_now(self):
        return NOW + timedelta(seconds=self.seconds)

    def monotonic_ns(self):
        return self.seconds * 10**9

    def sample(self, key, purpose, ordinal, limit):
        return 0

    def hit(self, event):
        self.arrivals.append(event.phase)
        self.pause(event)

    def runtime(self):
        cfg = load_config(Path(__file__).resolve().parents[1] / "config/replay.toml", environ={})
        scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
        return build_runtime(cfg, replay=ReplayPorts(scope, self, self, self.hit))


def initialize(db, rt):
    from novel.workflow import graph

    def accept(c, current):
        graph.create(c, BOOK, RUN, "origin")
        graph.add(c, BOOK, RUN, (graph.Task(1, "check", "origin", "票据", "核证"),))
        return Change(current, (RecordRef(BOOK, "run", 1, 1),), successors=(1,))

    Committer(db, rt).accept(replace(REQ, request_id="accept"), reserved_book=BOOK, write=accept)


@pytest.fixture
def book(tmp_path):
    from novel.workflow.lease import LeaseService

    clock = Clock()
    runtime = clock.runtime()
    with Database(tmp_path / "book.db", subject=runtime.scope.subject, book_id=BOOK) as db:
        initialize(db, runtime)
        yield clock, LeaseService(db, runtime)


def begin(service, lease, name="call1"):
    return service.begin(lease, name, REQ.fingerprint, "reserved1", NOW + timedelta(minutes=10))


def approve(service, lease):
    from novel.workflow import graph

    def write(c, current):
        graph.approve(c, BOOK, 1)
        return Change(
            current, (RecordRef(BOOK, "proof", 1, 1),), effects=(Effect("index", "ref1"),)
        )

    return Committer(service.db, service.runtime).apply(
        "approve", REQ, guard=service.guard(lease, REQ), write=write
    )


def test_case_U07_suspended_worker_returns_first(book):
    from novel.workflow.lease import Lost

    clock, service = book
    a = service.claim(1, "甲", KEY)
    assert a.until == NOW + timedelta(seconds=90)
    call = begin(service, a)
    service.sent(a, call)
    paused, release = Event(), Event()

    def pause(event):
        if event.phase == Phase.BEFORE_RECEIVE:
            paused.set()
            assert release.wait(5)

    clock.pause = pause
    with ThreadPoolExecutor(1) as pool:
        response = pool.submit(service.receive, a, call, "old")
        try:
            assert paused.wait(5)
            clock.seconds = 89
            with pytest.raises(Lost):
                service.claim(1, "乙", KEY)
            clock.seconds = 90
            b = service.claim(1, "乙", KEY)
            assert b.fence == a.fence + 1
        finally:
            release.set()
        assert response.result() is False
    with pytest.raises(Lost):
        service.renew(a)
    with pytest.raises(Conflict, match="lost_execution"):
        approve(service, a)
    with pytest.raises(Lost):
        begin(service, b, "call2")
    assert service.recover().tasks[0].call.state == "unknown"
    assert (
        service.db.read(lambda c: c.execute("SELECT result_ref FROM late_replies").fetchone()[0])
        == "old"
    )
    service.reconcile(b, call, "checked")
    receipt = approve(service, b)
    assert not service.receive(a, call, "late")
    plan = service.recover()
    assert not plan.ready and plan.tasks[0].result_ref == "checked"
    assert len(plan.pending) == 1 and plan.pending[0].receipt_id == receipt.receipt_id
    assert approve(service, b) == receipt
    assert sum(r.operation == "approve" for r in plan.receipts) == 1


def test_case_U07_loss_at_final_guard_rolls_back_approval(book):
    clock, service = book
    a = service.claim(1, "甲", KEY)
    service.save(a, "proof")

    def expire(event):
        if event.phase == Phase.BEFORE_COMMIT:
            clock.seconds = 90

    clock.pause = expire
    with pytest.raises(Conflict, match="lost_execution"):
        approve(service, a)
    plan = service.recover()
    assert plan.ready[0].action == "verify" and not plan.pending
    assert [r.operation for r in plan.receipts] == ["accept"]
    b = service.claim(1, "甲", KEY)
    assert approve(service, b).operation == "approve"


def test_case_U07_renew_wait_resume(book):
    from novel.workflow import graph
    from novel.workflow.lease import Lost

    clock, service = book
    a = service.claim(1, "甲", KEY)
    clock.seconds = 30
    live = service.renew(a)
    assert live.until == NOW + timedelta(seconds=120) and live.fence == a.fence
    clock.seconds = 90
    assert not service.recover().ready
    service.wait(a, "核原件", "证据到账")
    step = service.recover().tasks[0]
    assert (step.action, step.reason, step.resume_when) == ("waiting", "核原件", "证据到账")
    with pytest.raises(Lost):
        service.renew(a)
    service.db.write(lambda c: graph.resume(c, BOOK, 1, "证据到账"))
    b = service.claim(1, "甲", KEY)
    assert b.fence == a.fence + 1
    with pytest.raises(Lost):
        service.save(a, "stale")
    service.save(b, "new")
    assert approve(service, b).actual == REQ.expected


def test_case_U07_heartbeat_uses_independent_worker(book, monkeypatch):
    clock, service = book
    a = service.claim(1, "甲", KEY)
    confirmed = Event()
    original = service.renew

    def tick(lease):
        clock.seconds = 30
        newer = original(lease)
        confirmed.set()
        return newer

    monkeypatch.setattr(service, "renew", tick)
    with service.heartbeat(a, every=0.01):
        assert confirmed.wait(5)
    clock.seconds = 90
    assert not service.recover().ready
    clock.seconds = 120
    assert service.recover().ready[0].action == "execute"


def test_case_U07_rejection_and_fragment_survive_takeover(book):
    from novel.workflow.lease import Lost

    clock, service = book
    a = service.claim(1, "甲", KEY)
    first = begin(service, a)
    clock.seconds = 90
    assert service.recover().ready[0].action == "reconcile"
    b = service.claim(1, "乙", KEY)
    service.reject(b, first)
    second = begin(service, b, "call2")
    assert second.attempt == 2
    assert service.receive(b, second, "cut", complete=False) is True
    clock.seconds = 180
    step = service.recover().ready[0]
    assert step.action == "fragment" and step.call.result_ref == "cut"
    c = service.claim(1, "丙", KEY)
    with pytest.raises(Lost):
        begin(service, c, "call3")
    with pytest.raises(Lost):
        service.save(c, "bypass")


def test_case_U07_claim_race_and_lost_send(book):
    from novel.workflow.lease import Lost

    clock, service = book
    gate = Barrier(2)

    def pause(event):
        if event.phase == Phase.BEFORE_CLAIM:
            gate.wait(timeout=5)
        if event.phase == Phase.BEFORE_SEND:
            clock.seconds = 90

    clock.pause = pause

    def acquire(worker):
        try:
            return service.claim(1, worker, KEY)
        except Lost:
            return None

    with ThreadPoolExecutor(2) as pool:
        winners = [result for result in pool.map(acquire, ("甲", "乙")) if result]
    assert len(winners) == 1 and winners[0].fence == 1
    with pytest.raises(Lost, match="send_expired"):
        begin(service, winners[0])
    assert Phase.AFTER_SEND not in clock.arrivals
    assert service.recover().ready[0].action == "reconcile"


def test_case_U07_change_during_remote_call(book):
    from novel.workflow.lease import Lost

    clock, service = book
    a = service.claim(1, "甲", KEY)
    call = begin(service, a)
    service.sent(a, call)
    # Another authorized writer changes a required revision before graph refresh.
    other = replace(REQ, task_id=2, request_id="new")
    Committer(service.db, service.runtime).apply(
        "plan",
        other,
        guard=lambda c: True,
        write=lambda c, v: Change(
            replace(v, snapshot_id="s2", plan=1), (RecordRef(BOOK, "plan", 2, 1),)
        ),
    )
    assert not service.receive(a, call, "stale")
    clock.seconds = 90
    with pytest.raises(Lost):
        service.claim(1, "乙", KEY)
    step = service.recover().tasks[0]
    assert step.action == "blocked" and step.result_ref is None


def test_case_U07_guard_checks_task_without_rejecting_own_new_snapshot(book):
    from novel.workflow import graph
    from novel.workflow.lease import Lost

    _, service = book
    lease = service.claim(1, "甲", KEY)
    service.save(lease, "proof")
    with pytest.raises(Lost):
        service.guard(lease, replace(REQ, task_id=2))
    assert service.db.read(service.guard(lease, replace(REQ, run_id="other"))) is False

    def advance(c, v):
        graph.approve(c, BOOK, 1)
        return Change(replace(v, snapshot_id="s1", memory=1), (RecordRef(BOOK, "memory", 1, 1),))

    receipt = Committer(service.db, service.runtime).apply(
        "memory", REQ, guard=service.guard(lease, REQ), write=advance
    )
    assert receipt.actual.memory == 1 and not service.recover().ready


def test_case_U07_reject_misbound_call_and_archive_expired_response(book):
    from novel.workflow.lease import Lost

    clock, service = book
    lease = service.claim(1, "甲", KEY)
    call = service.begin(
        lease, "call1", REQ.fingerprint, "reservation", NOW + timedelta(seconds=30)
    )
    with pytest.raises(Lost, match="wrong_call"):
        service.receive(lease, replace(call, book_id="别书"), "foreign")
    clock.seconds = 30
    assert not service.receive(lease, call, "timeout")
    assert service.recover().tasks[0].call.state == "unknown"
    assert service.reconcile(lease, call, "confirmed")
    assert service.recover().tasks[0].result_ref == "confirmed"


def crash(path):
    from novel.workflow.lease import LeaseService

    clock = Clock(90)

    def stop(event):
        if event.phase == Phase.AFTER_RECEIVE:
            os._exit(81)

    clock.pause = stop
    rt = clock.runtime()
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        service = LeaseService(db, rt)
        b = service.claim(1, "乙", KEY)
        assert b.fence == 2
        call = begin(service, b)
        service.sent(b, call)
        service.receive(b, call, "saved")


def test_case_U07_crash_after_result_only_resumes_verification(tmp_path):
    from novel.workflow.lease import LeaseService, Lost

    path = tmp_path / "book.db"
    rt = Clock().runtime()
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        initialize(db, rt)
        LeaseService(db, rt).claim(1, "甲", KEY)
    result = subprocess.run(
        [sys.executable, "-I", "-B", __file__, str(path)], timeout=15, check=False
    )
    assert result.returncode == 81
    rt = Clock(180).runtime()
    with Database(path, subject=rt.scope.subject, book_id=BOOK) as db:
        service = LeaseService(db, rt)
        (step,) = service.recover().ready
        assert (step.action, step.result_ref, step.call.attempt) == ("verify", "saved", 1)
        c = service.claim(1, "丙", KEY)
        with pytest.raises(Lost):
            begin(service, c, "again")
        approve(service, c)
        assert not service.recover().ready
        assert db.read(lambda c: c.execute("SELECT count(*) FROM task_calls").fetchone()[0]) == 1


if __name__ == "__main__":
    crash(Path(sys.argv[1]))
