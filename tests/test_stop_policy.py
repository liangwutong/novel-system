"""E14. Pending events are anchored to verified occurrences, not paragraph position."""

from types import SimpleNamespace

import pytest

from novel.core.material import Span
from novel.delivery.prefix import ready_to_stop, stop_status

pytestmark = pytest.mark.offline


def record(kind, start=0):
    quote = SimpleNamespace(spans=(Span(3, start, start + 4),))
    item = SimpleNamespace(种类=kind, 附项=SimpleNamespace(动作="查验"))
    return SimpleNamespace(item=item, citations=(quote,))


@pytest.mark.parametrize("kind", ["言语", "约定", "知情", "称谓", "行动"])
def test_case_E14_narrative_hook_after_result_is_not_a_physical_dependency(kind):
    hook = record(kind, 5)
    if kind == "行动":
        hook.item.附项.动作 = "形成意图"
    frame = SimpleNamespace(
        rows=((1, "change", record("行动")), (2, "change", hook), (3, "pending", record("未完", 5)))
    )
    for chapters in (55, 56, 65, 75):
        assert ready_to_stop((3600,) * chapters, 200000, frame)
    # An independent action on the very same line cannot be discharged by dialogue.
    frame.rows += ((4, "pending", record("未完")),)
    assert not ready_to_stop((3600,) * 55, 200000, frame)


def test_case_E14_open_action_rechecks_by_locks_not_run_count_or_last_paragraph():
    frame = SimpleNamespace(rows=((1, "pending", record("未完")),))
    assert stop_status((3600,) * 54, 200000, frame) == "continue"
    for _ in range(4):
        assert stop_status((3600,) * 55, 200000, frame) == "continue"
    for chapters in (56, 65, 75):
        assert stop_status((3600,) * chapters, 200000, frame) == "recheck"
    assert stop_status((3600,) * 53 + (20000,), 200000, frame) == "recheck"
    frame.rows += ((2, "change", record("言语")), (3, "change", record("行动")))
    assert stop_status((3600,) * 56, 200000, frame) == "recheck"
    # Doubts, long-term open threads and newly received news without an open action stay open.
    frame.rows = ((1, "doubt", record("待辨")), (2, "change", record("知情")))
    assert stop_status((3600,) * 56, 200000, frame) == "pause"
