"""H05. Real D07 graphs, H04 solver and a second, integer-only check."""

from dataclasses import asdict, replace
from hashlib import sha256

import pytest

from novel.planning.bounds import Interval as I
from novel.planning.bounds import Layout, prepare
from novel.prompts.compile.model import canonical
from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline
LAYOUT = Layout((6,), (I(10, 100),) * 6, (I(),))


@pytest.fixture
def plan(archive):
    from novel.planning import joint as j
    from novel.planning import resources as r

    actions, svc, receipt = archive
    items = [step(f"交接{i}", deadline="未定", result=(f"回单{i}",)) for i in range(1, 7)]
    for item in items[:-1]:
        item["依据"] = ["记录1"]
    items[1]["前提"] = [[dict(引用=k, 条件="无")] for k in ("结果:交接1:1", "记录1")]
    graph = svc.db.read(lambda c: actions.build(c, receipt.actual, 1, items))
    return j, r, graph


def exact(x):
    return I(x, x)


def schedule(j, r, stage, deadline=24, release=1, travel=4):
    pools = tuple(r.Pool(k) for k in "甲乙丙")
    uses = []
    roads = []
    events = []
    for i, k in zip((1, 3, 5), "甲乙丙", strict=True):
        uses += [r.Use(i, (k,), "东", end=1, release=release), r.Use(i + 1, (k,), "西", prepare=1)]
        roads.append(r.Road(k, "东", "西", exact(travel if i == 1 else 4)))
        events.extend(
            [j.Event(i, day=exact(0), duration=exact(14)), j.Event(i + 1, duration=exact(8))]
        )
    res = r.Resources(stage, "移交表，半小时自傍晚起", pools, tuple(uses), tuple(roads))
    return j.Terms(
        events=tuple(events),
        gaps=tuple(j.Gap("finish", i, 0, None, deadline, "次日清晨前") for i in range(1, 7)),
        resources=res,
    )


@pytest.mark.parametrize("stage", ("D09", "D10", "D12", "E08"))
def test_case_H05_order_release_and_deadline(plan, stage):
    j, r, g = plan
    p = prepare(g, LAYOUT)
    for release, travel, earliest in ((1, 4, 14), (None, 4, 27), (1, 18, 28)):
        t = schedule(j, r, stage, earliest, release, travel)
        out = j.solve(g, LAYOUT, t)
        assert out.status == "可行"
        w = out.witness
        assert w.events[1].finish == earliest and j.verify(g, p, t, w)
        assert len(w.allocation.legs) == 3 and w.allocation.assigned == tuple("甲甲乙乙丙丙")
        assert not j.verify(g, p, t, replace(w, allocation=replace(w.allocation, legs=())))
        for end in (earliest - 1, 24):
            other = schedule(j, r, stage, end, release, travel)
            got = j.solve(g, LAYOUT, other, previous=w)
            assert got.status == ("可行" if earliest <= end else "无解")
            if other != t:
                assert not out.current(p, other)


def test_case_H05_only_proposed_road_is_rejected(plan):
    j, r, g = plan
    t = schedule(j, r, "D09", travel=18)
    res = t.resources
    alternative = r.Road("甲", "东", "西", exact(4), window=I(4, 6), wait=2)
    proposed = replace(res, roads=(*res.roads, alternative), chosen=((1, 2, 1),))
    bad = j.solve(g, LAYOUT, replace(t, resources=proposed))
    assert (bad.status, bad.return_to) == ("无解", "方案")
    free = replace(proposed, chosen=())
    w = j.solve(g, LAYOUT, replace(t, resources=free)).witness
    leg = next(hop for hop in w.allocation.legs if hop.before == 1)
    assert (leg.road, leg.departure, leg.arrival) == (4, 4, 8)
    for revision in (
        replace(alternative, allowed=False),
        replace(alternative, window=exact(2)),
        replace(alternative, origin="西"),
    ):
        changed = replace(t, resources=replace(free, roads=(*res.roads, revision)))
        assert not j.verify(g, prepare(g, LAYOUT), changed, w)
        assert j.solve(g, LAYOUT, changed, previous=w).status == "无解"


def test_case_H05_no_resource_keeps_old_digest(plan):
    j, r, g = plan
    p = prepare(g, LAYOUT)
    terms = j.Terms()
    data = asdict(terms)
    del data["resources"]
    old = sha256(canonical([p.fingerprint, data]).encode()).hexdigest()
    out = j.solve(g, LAYOUT, terms)
    assert out.fingerprint == old and out.witness.allocation is None
    assert not j.verify(g, p, terms, replace(out.witness, allocation=r.Allocation((), ())))


def test_case_H05_precise_road_bounds_and_clock_changes(plan):
    j, r, g = plan
    t = schedule(j, r, "D10")
    res = t.resources
    for duration, expected in (
        (I(2, 14), "可行"),
        (I(2, 16), "待算"),
        (I(2), "待算"),
        (I(17), "无解"),
    ):
        road = replace(res.roads[0], duration=duration)
        revised = replace(res, roads=(road, *res.roads[1:]))
        assert j.solve(g, LAYOUT, replace(t, resources=revised)).status == expected
    unknown = replace(res, clocks=(r.Clock(1, "西域", "当地酉时", "地方历", "时辰"),))
    assert j.solve(g, LAYOUT, replace(t, resources=unknown)).status == "待算"


def test_case_H05_shared_drop_half_open_optional_and_qualification(plan):
    j, r, g = plan
    t = j.Terms(
        events=(
            j.Event(1, day=exact(3), duration=exact(2)),
            j.Event(2, day=exact(5), duration=exact(2)),
        )
    )
    uses = (
        r.Use(0, ("席",), "厅", start=3, release=5),
        r.Use(1, ("席", "备"), "厅", pending=("备",), when=(2, 1)),
        r.Use(2, ("席",), "厅", quantity=2),
    )
    res = r.Resources("D12", "排班", pools=(r.Pool("席", exact(2)), r.Pool("备")), uses=uses)

    def run(spec, choice):
        return j.solve(g, LAYOUT, replace(t, resources=spec, chosen=((2, choice),)))

    w = run(res, 1).witness
    assert w.allocation.assigned == ("席", "席", "席")
    assert run(res, 2).witness.allocation.assigned == ("席", None, "席")
    assert run(replace(res, pools=(r.Pool("席", I(1, 3)), r.Pool("备"))), 2).status == "待算"
    crowded = replace(res, uses=(replace(uses[0], quantity=2), *uses[1:]))
    assert run(crowded, 1).status == "待算"
    assert run(crowded, 2).status == "可行"
    allowed = replace(crowded, uses=(crowded.uses[0], replace(uses[1], pending=()), uses[2]))
    assert run(allowed, 1).witness.allocation.assigned[1] == "备"


def test_case_H05_only_adjacent_hops_count_and_no_subcycles(plan):
    j, r, g = plan
    uses = tuple(r.Use(i, ("人",), s) for i, s in enumerate("东南西", 1))
    roads = (r.Road("人", "东", "南", exact(1)), r.Road("人", "南", "西", exact(1)))
    res = r.Resources("D10", "三站", pools=(r.Pool("人"),), uses=uses, roads=roads)
    t = j.Terms(
        events=tuple(j.Event(i, day=exact((i - 1) * 2), duration=exact(1)) for i in range(1, 4)),
        resources=res,
    )
    w = j.solve(g, LAYOUT, t).witness
    assert [(hop.before, hop.after) for hop in w.allocation.legs] == [(1, 2), (2, 3)]
    disconnected = replace(
        res, roads=(r.Road("人", "东", "南", exact(0)), r.Road("人", "南", "东", exact(0)))
    )
    assert j.solve(g, LAYOUT, j.Terms(resources=disconnected)).status == "无解"


def test_case_H05_in_transit_cannot_be_spent_twice(plan):
    j, r, g = plan
    stock = r.Stock("夏", "东", "斤", exact(5))
    stocks = (stock, replace(stock, site="西", initial=exact(0)))
    road = r.Road("货船", "东", "西", exact(3))
    transfer = r.Flow(1, 2, exact(4), r.At(1), r.At(2), road)
    spend = r.Flow(2, None, exact(4), r.At(3, order=1))
    res = r.Resources("E08", "货账", stocks=stocks, flows=(transfer, spend))

    def run(spec, tick=4):
        events = tuple(j.Event(i, day=exact(x)) for i, x in enumerate((1, 4, tick), 1))
        return j.solve(g, LAYOUT, j.Terms(events=events, resources=spec))

    assert run(res).status == "可行"
    assert run(res, 3).status == "无解"
    assert run(replace(res, flows=(transfer, replace(spend, at=r.At(3))))).status == "无解"
    first = r.Flow(1, None, exact(2), r.At(3))
    assert run(replace(res, flows=(transfer, first)), 2).status == "无解"
    for amount, expected in ((I(5), "可行"), (I(1, 4), "待算"), (I(1, 3), "无解")):
        assert (
            run(replace(res, stocks=(replace(stock, initial=amount), stocks[1]))).status == expected
        )
    for bad in (replace(stocks[1], batch="春"), replace(stocks[1], unit="两")):
        with pytest.raises(ValueError, match="stock"):
            run(replace(res, stocks=(stock, bad)))


def test_case_H05_message_availability_requires_receipt_and_sender_knowledge(plan):
    j, r, g = plan
    m = r.Message(
        "原信甲", r.At(1), r.At(2, "known"), r.Road("驿站", "东", "西", exact(3)), received=True
    )

    def send(sender, reader, letter=m):
        events = (
            j.Event(1, day=exact(4), known=exact(sender)),
            j.Event(2, day=exact(9), known=exact(reader), reveal=exact(5)),
        )
        return j.solve(
            g,
            LAYOUT,
            j.Terms(events=events, resources=r.Resources("E08", "转述", messages=(letter,))),
        )

    assert send(4, 7).status == "可行"
    assert send(5, 8).status == "无解"
    assert send(4, 6).status == "无解"
    assert send(4, 10).status == "无解"
    assert send(4, 7, replace(m, received=None)).status == "待算"
    assert send(4, 7, replace(m, received=False)).status == "无解"


def test_case_H05_no_antidated_transfer_or_later_credit_to_cover_shortage(plan):
    j, r, g = plan
    stock = r.Stock("封存", "东", "箱", exact(2))
    stocks = (stock, replace(stock, site="西", initial=exact(0)))
    transfer = r.Flow(
        1, 2, exact(2), r.At(1, order=2), r.At(2, order=1), r.Road("货车", "东", "西", exact(0))
    )
    res = r.Resources("D09", "清点", stocks=stocks, flows=(transfer,))
    t = j.Terms(events=(j.Event(1, day=exact(3)), j.Event(2, day=exact(3))), resources=res)
    assert j.solve(g, LAYOUT, t).status == "无解"
    later = replace(transfer, usable=r.At(2, order=3))
    accepted = replace(t, resources=replace(res, flows=(later,)))
    w = j.solve(g, LAYOUT, accepted).witness
    assert w and not j.verify(g, prepare(g, LAYOUT), t, w)
    spend = r.Flow(2, None, exact(1), r.At(1))
    refill = r.Flow(None, 2, I(), r.At(2, order=1))
    assert (
        j.solve(g, LAYOUT, replace(t, resources=replace(res, flows=(refill, spend)))).status
        == "无解"
    )


def test_case_H05_original_clock_precision_and_cross_component_gap(plan):
    j, r, g = plan
    c = r.Clock(1, "海岛", "天亮后三至四时", "地方历", "整时", unit="时", offset=5, stride=2)
    assert c.ticks(I(3, 4)) == I(11, 13)
    assert c.ticks(I(1), duration=True) == I(2)
    t = j.Terms(
        resources=r.Resources("D10", "异地", clocks=(c,)),
        gaps=(j.Gap("day", 1, 2, 0, 0, "须同时"),),
    )
    assert j.solve(g, LAYOUT, t).status == "待算"
    aligned = replace(t, resources=replace(t.resources, clocks=(c, replace(c, action=2))))
    assert j.solve(g, LAYOUT, aligned).status == "可行"


def test_case_H05_unknown_credit_cannot_be_unlimited(plan):
    j, r, g = plan
    res = r.Resources("E08", "件数", stocks=(r.Stock("账", "西", "箱", exact(0)),))
    spend = r.Flow(1, None, exact(4), r.At(2))
    for tick, expected in ((1, "待算"), (3, "无解")):
        refill = r.Flow(None, 1, I(), r.At(1))
        t = j.Terms(
            events=(j.Event(1, day=exact(tick)), j.Event(2, day=exact(2))),
            resources=replace(res, flows=(spend, refill)),
        )
        assert j.solve(g, LAYOUT, t).status == expected
