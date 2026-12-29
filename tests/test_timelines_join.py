"""H13. Arrival order of callbacks must not decide custody, message delivery or seat priority."""

from dataclasses import replace

import pytest

from novel.memory import transfer
from novel.planning.design import Trial
from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_resources import LAYOUT, exact
from tests.test_planning_resources import plan as plan
from tests.test_transfer import action, page

pytestmark = pytest.mark.offline


def test_case_H13_one_meeting_joint_travel_and_missing_receiver(plan, tmp_path):
    from novel.planning.timelines import Line, Mark, Proposition, Relay, converge, trace

    j, r, g = plan
    lines = (
        ("沈禾在岸边看见渡船已靠岸。", "沈禾", "渡船", "目送", "已靠岸"),
        ("沈禾将船期交给驿站信使。", "沈禾", "信", "交出", "已寄出"),
        ("许川在山间收到了船期信。", "许川", "信", "收下", "已收到"),
        ("许川在山间拆信读到船期。", "许川", "信", "拆信", "已读"),
    )
    case = page(
        tmp_path, transfer, [action(*row) for row in lines], branch=None, book=g.snapshot.book_id
    )
    pins = tuple(e.source for e in case.changes)
    root = Proposition("船期", "观察", 1, "已靠岸", Mark(1, pins[0]))
    road = r.Road("驿站", "岸", "山", exact(1))
    letter = Relay("信1", "船期", 1, 3, road, Mark(2, pins[1]), Mark(3, pins[2]), Mark(3, pins[3]))
    facts = trace((root, letter), 8, (1, 13, 999))
    pool = r.Pool("船位", exact(2))
    berth = r.Use(1, ("船位",), "桥")
    a = Line(1, Mark(1, pins[0]), r.Road("实体1", "岸", "桥", exact(2)), uses=(berth,))
    b = Line(
        3,
        Mark(3, pins[2]),
        r.Road("实体3", "山", "桥", exact(2)),
        needs=(("信1", "读到"),),
        uses=(berth,),
    )

    def selected(day, seats=2):
        place = r.Resources("D12", "渡口", pools=(replace(pool, capacity=exact(seats)),))
        events = (j.Event(1, day=exact(day), duration=exact(1)),)
        return Trial(g, LAYOUT, j.Terms(events=events, resources=place))

    def visit(schedule, lines=(a, b), ledger=facts):
        return converge(schedule, 1, lines, ledger)

    ok = visit(selected(5))
    assert ok.check() and ok.seal() == visit(selected(5), (b, a)).seal()
    assert not visit(selected(4)).check()
    later = trace((root, replace(letter, read=Mark(4, pins[3]))), 8, (1, 4, 999))
    assert not visit(selected(5), ledger=later).check()
    assert visit(selected(6), ledger=later).check()
    assert not visit(selected(5, 1)).check()
    assert visit(selected(5, 1), (a,)).check()
    undelivered = trace((root, replace(letter, received=None, read=None)), 8, (1, 13, 999))
    assert not visit(selected(5), ledger=undelivered)
    assert visit(selected(5), (a,), undelivered).check()
    other = replace(b, road=replace(b.road, destination="北岸"))
    with pytest.raises(ValueError):
        visit(selected(5), (a, other))
