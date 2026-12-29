"""D07. A hard prose limit is a condition on the layout, never an event in the book."""

from dataclasses import replace

import pytest

from novel.book.resolve import Condition
from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


def rule(n, scope, low=None, high=None):
    return Condition(
        n,
        1,
        n,
        None,
        "取值",
        "整数" if low is not None else "无界",
        low,
        "整数" if high is not None else "无界",
        high,
        "字",
        "未说明",
        scope,
    )


def test_case_D07_only_separate_unconditional_prose_limits_leave_the_story_graph(archive):
    from novel.planning.actions import Graph

    actions, svc, issued = archive
    base = svc.db.read(lambda c: actions.build(c, issued.actual, 1, [step()]))
    ban = rule(2, "每章正文", high=3200)
    more = rule(3, "全书正文", low=6000)
    memory = replace(base.memory, conditions=(ban, more))
    assert actions.length_rules(memory) == {2: ban, 3: more}
    data = base.data.model_copy(deep=True)
    with pytest.raises(ValueError, match="missing_evidence"):
        Graph(base.snapshot, 1, memory, data, set())
    data.actions[0] = data.actions[0].model_copy(update={"依据": ["记录1"]})
    clean = Graph(base.snapshot, 1, memory, data, set())
    assert not clean.requirements and not clean.bans and not clean.progress()
    for changed in (
        replace(more, anchor="信上字数"),
        replace(more, activation="晴天"),
        replace(more, lhs=1),
        replace(more, unit="章"),
        replace(more, low_state="待查"),
    ):
        assert not actions.length_rules(replace(memory, conditions=(changed,)))
    mixed = replace(
        memory, conditions=(more, replace(more, position=2, anchor="故事时间", unit="日"))
    )
    assert not actions.length_rules(mixed)
    assert Graph(base.snapshot, 1, mixed, base.data, set()).requirements == (3,)
