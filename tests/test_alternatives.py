"""H06. Anonymous comparison never grants either draft permission to bypass P02."""

import pytest

from tests import test_planning_book as book

pytestmark = pytest.mark.offline


def ballot(a, b, choice="甲"):
    return dict(
        决定=choice,
        甲的依据=dict(引句=a, 后果="船行得以复航"),
        乙的依据=dict(引句=b, 后果="须先停航一晚"),
        取舍="保住当日通航，却失去夜间查账的机会。",
    )


def test_case_H06_blind_reversal_and_quotes():
    from novel.planning.alternatives.protocol import Verdict, decide, distinct, outline
    from novel.planning.book import Proposal

    original = book.plan()
    other = book.plan()
    other["全书方向"] = "改换标题"
    other["分卷草案"][0]["关键行动"][0]["行动"]["描述"] = "沈禾亲手交出原账册，许川接过。"
    a = Proposal(**original)
    assert not distinct(a, Proposal(**other))
    line = "沈禾先停航查账，再亲手将原账册交给许川。"
    other["分卷草案"][0]["经历"] = "先停航查账"
    other["分卷草案"][0]["关键行动"][0]["行动"]["描述"] = line
    b = Proposal(**other)
    assert distinct(a, b)
    plans = (outline(a), outline(b))
    for index, words in enumerate(((book.ACT, line), (line, book.ACT))):
        rows = (plans[index], plans[1 - index])
        assert decide(rows, index, Verdict(**ballot(*words, "甲乙"[index]))) == 0
        assert decide(rows, index, Verdict(**ballot(*words, "均可"))) == 0
        with pytest.raises(ValueError):
            decide(rows, index, Verdict(**ballot(*words[::-1])))
        with pytest.raises(ValueError):
            decide(rows, index, Verdict(**ballot(*words, "需复核")))


def test_case_H06_rank_distinct_dependencies_and_pause_on_bias():
    from types import SimpleNamespace

    from novel.planning.actions import ResultRef
    from novel.planning.alternatives.learning import impacts
    from novel.planning.alternatives.protocol import position_bias

    g = SimpleNamespace(
        actions={1: None, 2: None, 3: None},
        order=(2, 1, 3),
        before={1: 3},
        version=4,
        reverse={
            ResultRef("书", 4, 2, 1): ((1, 1, 1), (1, 2, 2)),
            ResultRef("书", 2, 1, 1): ((2, 1, 1),),
        },
    )
    assert impacts(g) == {1: 1, 2: 2, 3: 0}
    assert position_bias([("甲", "甲"), ("甲", "甲")])
    assert not position_bias([("甲", "乙"), ("乙", "甲")])
