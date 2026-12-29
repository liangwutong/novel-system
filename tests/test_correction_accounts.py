"""N07. Ring-fence disputed stock at its own story time, across replay and planning."""

import pytest

from novel.memory import ledger
from novel.planning.bounds import Interval
from novel.planning.resources import At
from tests.test_resource_memory import change, data, opening

pytestmark = pytest.mark.offline
SOURCE = ledger.Account(1, "粮", "甲批", "东仓", "份")
TARGET = ledger.Account(2, "粮", "甲批", "西仓", "份")


def test_case_N07_do_not_revive_old_stock_or_ship_it_after_exclusion(tmp_path):
    projection, versions = data(
        tmp_path,
        [
            opening(),
            change("许川西仓甲批粮实存零份。", "实存", 0, 0, 0, west=True),
            change("沈禾东仓乙批粮实存两份。", "实存", 0, 2, 2, batch="乙批"),
            opening(8),
            opening(9),
            change("沈禾将东仓甲批粮按运七发出四份。", "发出:运七", -4),
            change("许川在西仓按运七接收甲批粮四份。", "接收:运七", 4, west=True),
        ],
        days=[1, 1, 1, 2, 2, 3, 4],
    )
    # E10 removes exactly the conflicting pair, leaving the old, otherwise valid receipt.
    projection.disputes = {31: tuple(projection.events[3:5])}
    del projection.events[3:5]
    projection.unresolved = [e for e in projection.unresolved if e.event not in (4, 5)]
    earlier = ledger.replay(projection, versions, day=1)
    now = ledger.replay(projection, versions, day=2)
    assert earlier.balance(SOURCE).available == 10
    assert now.balance(SOURCE).available is None
    assert now.balance(SOURCE).actual is None and now.balance(SOURCE).issues
    assert [e.event for e in now.balance(SOURCE).entries] == [1] and not now.pending
    assert now.balance(ledger.Account(1, "粮", "乙批", "东仓", "份")).available == 2
    claim = ((SOURCE, At(1), 1),)
    old, blocked = (book.resources("D12", claim) for book in (earlier, now))
    assert old.source != blocked.source
    assert old.stocks[0].initial == Interval(10, 10) and blocked.stocks[0].initial == Interval()
    late = ledger.replay(projection, versions)
    assert late.transit("运七") is None and late.balance(TARGET).actual == 0
    assert late.balance(TARGET).available is None
    assert [e.event for e in late.pending] == [6, 7]
    projection.disputes.clear()
    restored = ledger.replay(projection, versions)
    assert restored.balance(SOURCE).available == 6 and restored.balance(TARGET).available == 4
