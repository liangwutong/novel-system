"""H13. One event can gain an interpretation without changing its earlier witnesses."""

from dataclasses import replace

import pytest

from novel.planning.bounds import Interval
from novel.planning.resources import Road
from tests.test_voice import meeting

pytestmark = pytest.mark.offline


def test_case_H13_version_paths_keep_each_listener_and_disclosure_in_place(tmp_path):
    from novel.planning.timelines import Mark, Proposition, Relay, trace

    idx, _ = meeting(tmp_path)
    pins = idx.chain.projection.reader

    def at(day, n):
        return Mark(day, pins[n - 1])

    route = Road("船夫", "东", "西", Interval(2, 3))
    root = Proposition("初见", "观察", 1, "清点行李", at(1, 7))
    opinion = Proposition("猜测", "解释", 1, "可能出门", at(2, 8), ("初见",))
    sent = Relay("传话", "猜测", 1, 3, route, at(3, 9), at(5, 9), at(6, 9), text="今日启程")
    another = replace(sent, key="支线", receiver=5)
    modern = Relay(
        "更正",
        "初见",
        1,
        3,
        route,
        at(7, 10),
        at(9, 11),
        at(10, 11),
        at(11, 11),
        at(12, 11),
        text="明早才走",
    )
    ledge = Proposition("推断", "推断", 3, "行李已有安排", at(12, 12), ("更正",))
    blame = Proposition("责任", "责任", 3, "交给老张", at(13, 13), ("推断",))
    chain = (blame, modern, another, sent, opinion, root, ledge)

    def read(day, seq=chain, stop=13):
        return trace(seq, day, (1, stop, pins[stop - 1].spans[0].end))

    assert read(4).versions["传话"].stage == "发出"
    assert read(5).versions["传话"].stage == "实收"
    assert not read(5).knows("传话", 3)
    early = read(7)
    assert early.knows("传话", 3) and not early.knows("传话", 5)
    assert early.knows("支线", 5) and not early.knows("更正", 3)
    assert not early.independent("传话", "支线")
    assert not read(10).knows("更正", 3, "理解")
    assert not read(11).knows("更正", 3, "采信")
    assert not read(13, stop=10).knows("更正", 3)
    late = read(13)
    assert late.knows("更正", 3, "采信") and late.knows("传话", 3)
    assert late.versions["责任"].layer == "责任" and late.versions["初见"].text == "清点行李"
    assert read(13, tuple(reversed(chain))) == late
    lost = replace(another, received=None, read=None)
    absent = read(9, (root, opinion, sent, lost))
    assert absent.versions["支线"].stage == "可能抵达"
    assert absent.knows("传话", 3) and not absent.knows("支线", 5)
    assert not read(7, (root, opinion, replace(sent, received=at(4, 9)))).knows("传话", 3)
    assert not read(9, (root, opinion, replace(sent, sender=4))).knows("传话", 3)
    assert not read(9, (root, opinion, replace(sent, channel=replace(route, allowed=False)))).knows(
        "传话", 3
    )


def test_case_H13_year_precision():
    from novel.planning.timelines import age

    assert age(Interval(100, 100), Interval(120, 120)) == Interval(19, 20)
    assert age(Interval(100, 102), Interval(121, 122)) == Interval(18, 22)
    assert age(Interval(100, 100), Interval(120, 120), birthday=True) == Interval(20, 20)
    assert age(Interval(100, 100), Interval(120, 120), birthday=False) == Interval(19, 19)
    assert age(Interval(100, 100), Interval(120, 120), aligned=False) is None


def test_case_H13_actor_cannot_derive_from_an_unheard_version(tmp_path):
    from novel.planning.timelines import Mark, Proposition, trace

    index, _ = meeting(tmp_path)
    pins = index.chain.projection.reader
    original = Proposition("目击", "观察", 1, "看见行李", Mark(1, pins[6]))
    borrowed = Proposition("越权", "推断", 3, "可能离开", Mark(2, pins[7]), ("目击",))
    private = replace(original, key="读者", actor=0)
    leaked = replace(borrowed, key="未到", actor=1, based=("读者",))
    t = trace((original, borrowed, private, leaked), 2, (1, 9, 999))
    assert not t.knows("越权", 3) and not t.knows("未到", 1)
