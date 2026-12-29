"""A real three-chapter offline chain with a lost lock acknowledgement."""

import pytest

from novel.commit.publish import Publisher
from novel.core.runtime import Phase
from novel.memory.replay import Replay
from novel.workflow import graph
from novel.workflow.continue_book import advance
from tests import test_terminal_flow as sample
from tests.continuation_fixtures import line
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_continue_chapter import write_next
from tests.test_continue_evidence import approved as approved
from tests.test_continue_evidence import assigned as assigned
from tests.test_continue_evidence import base as base
from tests.test_continue_evidence import checked
from tests.test_continue_evidence import comparison_for as comparison_for
from tests.test_continue_evidence import first_lock as first_lock
from tests.test_continue_evidence import fixture as fixture
from tests.test_continue_evidence import library as library
from tests.test_continue_evidence import next_plan as next_plan
from tests.test_continue_evidence import opened as opened
from tests.test_continue_evidence import ordinary_case as ordinary_case
from tests.test_continue_evidence import planned as planned
from tests.test_continue_evidence import ready as ready
from tests.test_continue_evidence import released as released
from tests.test_continue_evidence import second_checked as second_checked
from tests.test_continue_evidence import second_draft as second_draft
from tests.test_continue_evidence import source as source
from tests.test_preflight import gate

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def preflight(assigned, checks):
    _, case, s, plan = assigned
    title = sample.named(case, s, checks[2].candidate.version.text.sha256)
    assert title.number == plan.chapter
    service = gate(assigned, (*checks, title), False)
    request = service.prepare(f"第{plan.chapter}章").request
    assert request and request.payload["parent_receipt"] == plan.start_receipt
    return service, request


def complete(opened, second_draft, second_checked, library):
    _, (_, (_, svc, store, clock), gw, _), _, _ = opened
    second, req = preflight(second_draft, second_checked)

    def crash(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "lock":
            raise RuntimeError("lost_ack")

    clock.pause = crash
    with pytest.raises(RuntimeError, match="lost_ack"):
        Publisher(second).submit(req)
    clock.pause = lambda _: None
    replay = Replay(svc, store)
    state = replay.resume()
    assert state.stage == "impact" and state.receipt == replay.lookup(req) == Publisher(
        second
    ).submit(req)
    assert state.receipt.successors == (state.task,)
    carry = advance(gw, store, state.receipt.receipt_id)
    assert carry == advance(gw, store, state.receipt.receipt_id)
    assert len(carry.successors) == 1
    third_task = carry.successors[0]
    assert svc.db.read(lambda c: graph.current(c, svc.book, third_task)["acceptance"]) == "P07"
    resumed = replay.resume()
    assert (resumed.stage, resumed.task) == ("P07", third_task)
    third_draft = write_next(opened)
    third, key = preflight(third_draft, checked(third_draft, library))
    last = Publisher(third).submit(key)
    assert replay.resume().receipt == last
    frames = replay.resume().frames
    assert tuple(f.chapter for f in frames) == (1, 2, 3)
    for prev, after in zip(frames[:-1], frames[1:], strict=True):
        assert after.request.payload["parent_receipt"] == prev.receipt
    assert tuple(f.version.text.sha256 for f in frames) == tuple(
        f.request.payload["final"][2] for f in frames
    )
    assert len({f.receipt for f in frames}) == 3
    stop = advance(gw, store, last.receipt_id)
    assert not stop.successors

    def check(c):
        task = graph.current(c, svc.book, last.successors[0])
        assert task["state"] == "blocked" and task["reason"] == "volume_boundary"
        assert (
            c.execute(
                "SELECT count(*) FROM volume_steps WHERE json_extract(scope,'$.mode')='rolling'"
            ).fetchone()[0]
            == 1
        )
        assert c.execute("SELECT count(*) FROM chapters").fetchone()[0] == 3
        assert not c.execute("SELECT 1 FROM tasks WHERE chapter>=4").fetchone()

    svc.db.read(check)
    return frames


def test_case_E14_three_adjacent_locks(second_draft, second_checked, opened, library):
    pages = complete(opened, second_draft, second_checked, library)
    for p in pages:
        assert p.version.locate(1, line(p.chapter)).unique().quote == line(p.chapter)


def test_case_E14_no_exposed_origin_allows_private_planning(ordinary_case, opened):
    service, req = ordinary_case
    first = Publisher(service).submit(req)
    _, (_, (_, svc, store, _), gw, _), _, _ = opened
    event = advance(gw, store, first.receipt_id)
    assert len(event.successors) == 1
    task = svc.db.read(lambda c: graph.current(c, svc.book, event.successors[0]))
    assert task["acceptance"] == "P03.rolling" and task["chapter"] == 2
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == first.actual


def test_case_E14_changed_approval_halts_the_second_lock(second_draft, second_checked):
    service, req = preflight(second_draft, second_checked)
    writer = second_checked[2].candidate.manifest["calls"][0]["packet"]
    assert service.release.gateway.approval.revoke(writer) == 1
    # E08 verifies the original W01 history before considering any later grant.
    with pytest.raises(ValueError, match="changed_history"):
        Publisher(service).submit(req)
    assert service.db.read(lambda c: c.execute("SELECT count(*) FROM chapters").fetchone()[0]) == 1
    assert (
        service.db.read(lambda c: c.execute("SELECT count(*) FROM chapter_impacts").fetchone()[0])
        == 1
    )
