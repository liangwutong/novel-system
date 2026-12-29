"""Crash on either side of the SQLite commit. Restart from the published head."""

import pytest

from novel.core.runtime import Phase
from tests.test_opening_memory import api as api
from tests.test_opening_memory import prepared as prepared
from tests.test_opening_memory import ready as ready
from tests.test_opening_memory import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("phase,committed", [(Phase.BEFORE_COMMIT, 0), (Phase.AFTER_COMMIT, 1)])
def test_case_D06_crash_retains_exactly_one_planning_root_and_original_receipt(
    prepared, phase, committed
):
    from novel.memory.opening import Opening

    (_, service, store, clock), gateway = prepared

    def interrupt(event):
        if event.phase == phase:
            raise InterruptedError

    def inspect(c):
        return c.execute("""SELECT p.plan_task, CAST(r.receipt_id AS TEXT), t.state FROM memory_publications p
          JOIN receipts r USING(book_id,operation,request_id)
          JOIN tasks t ON t.book_id=p.book_id AND t.task_id=p.plan_task""").fetchall()

    clock.pause = interrupt
    with pytest.raises(InterruptedError):
        Opening(service, store).publish()
    assert gateway.committer.current().memory == committed
    before = service.db.read(inspect)
    assert len(before) == committed
    clock.pause = lambda _: None
    clock.seconds = 100
    receipt = Opening(service, store).publish()
    assert Opening(service, store).publish() == receipt
    assert len(receipt.successors) == 1
    expected = [(receipt.successors[0], receipt.receipt_id, "ready")]
    if committed:
        assert list(map(tuple, before)) == expected
    assert list(map(tuple, service.db.read(inspect))) == expected
