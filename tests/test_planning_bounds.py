"""D08. Hard temporal windows, flexible prose and stable-prefix projections."""

from dataclasses import replace
from itertools import product

import pytest

from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


@pytest.fixture
def api():
    from novel.planning import bounds

    return bounds


def test_case_D08_chapter_eight_same_chapter_and_unbounded(api):
    first = api.Span(2, 0, 8, 8, "第八章交账")
    for gap in (0, 1, 2):
        ahead = api.Span(2, 1, gap, None, "至迟提前完成")
        trial = api.schedule(3, (first, ahead))
        assert not trial.cycle
        assert trial.windows == {
            1: api.Interval(1, 8 - gap),
            2: api.Interval(8, 8),
            3: api.Interval(1, None),
        }
        assert trial.forced == {2: 8}
    wrong = api.schedule(3, (first, ahead, api.Span(1, 0, 7, None, "第七章才拿到")))
    loop = wrong.cycle
    assert not wrong.windows and sum(e.weight for e in loop) < 0
    assert all(a.end == b.start for a, b in zip(loop, loop[1:] + loop[:1], strict=True))
    assert {edge.basis.source for edge in loop} == {"第八章交账", "至迟提前完成", "第七章才拿到"}
    # A negative cycle need not be reachable from the real zero.
    hidden = api.schedule(4, (api.Span(4, 3, 1, None, "先"), api.Span(3, 4, 1, None, "后")))
    assert hidden.cycle and {e.start for e in hidden.cycle} == {3, 4}


def test_case_D08_integer_chapter_windows_equal_enumeration(api):
    domain = tuple(api.Span(i, 0, None, 4, "卷界") for i in range(1, 4))
    for d1, d2, d3 in product((-2, 0, 1, 2), repeat=3):
        extra = (
            api.Span(2, 1, d1, None, "交接"),
            api.Span(1, 3, None, d2, "跨卷"),
            api.Span(3, 2, d3, 2, "期限"),
        )
        actual = api.schedule(3, domain + extra)
        possible = [
            x
            for x in product(range(1, 5), repeat=3)
            if x[1] - x[0] >= d1 and x[0] - x[2] <= d2 and d3 <= x[2] - x[1] <= 2
        ]
        assert bool(actual.cycle) == (not possible)
        if possible:
            assert actual.windows == {
                i: api.Interval(min(xs), max(xs))
                for i, xs in enumerate(zip(*possible, strict=True), 1)
            }
            assert tuple(actual.witness[i] for i in range(1, 4)) in possible


def four(api):
    return api.Layout(
        (2, 4),
        (api.Interval(1000, 4000),) * 4,
        (api.Interval(), api.Interval(0, 4500)),
        api.Interval(10000, 10000),
    )


def test_case_D08_actual_prefix_does_not_spend_later_chapters(api):
    spec = four(api)
    free = api.lengths(spec)
    assert free.witness == (2500,) * 4
    for n in (500, 1500, 4000, 12000):
        result = api.lengths(spec, candidate=n)
        assert not result.conflict
        assert result.witness == (n, *free.witness[1:])
        assert result.deviation == n - 2500
    exact = (800, 4300, 2000, 12000)
    assert api.lengths(spec, locked=exact).witness == exact
    with pytest.raises(ValueError):
        api.lengths(replace(spec, ends=(2, 3)))
    with pytest.raises(ValueError):
        api.lengths(spec, locked=exact, candidate=2000)


def test_case_D08_reforecast_and_unicode(api):
    plan = api.Layout((8,), (api.Interval(1800),) * 8, (api.Interval(),), target=20000)
    previous = (2800,) * 5
    draft = api.lengths(plan, locked=previous, candidate=2700)
    assert draft.deviation == 300 and sum(draft.witness) == 20300
    assert draft.witness[-2:] == (1800, 1800)
    assert api.count("沈，Ａ e\u0301\n١²③0💬") == 5
    assert api.lengths(plan, locked=previous, candidate=1799).witness[5] == 1799


def test_case_D08_independent_estimates_across_volumes(api):
    for a, b, t in product((1, 2, 3), (2, 4, 5), (4, 7, 10, 12)):
        layout = api.Layout(
            (1, 3), (api.Interval(),) * 3, (api.Interval(a), api.Interval(b)), target=t
        )
        result = api.lengths(layout, locked=(t,), candidate=a)
        assert result.witness == (t, a, b // 2)
        assert result.deviation == a + b // 2
        assert result.volumes[1].low == a + b // 2


def test_case_D08_real_plan_source_trace_and_separate_route_gate(api, archive):
    actions, svc, receipt = archive
    s = receipt.actual

    def plan(items, v):
        return svc.db.read(lambda c: actions.build(c, s, v, items))

    g = plan([step(deadline="第4章"), step("交账", routes=[["结果:查账:2"]], deadline="第4章")], 1)
    spec = four(api)
    fixed = api.Span(2, 0, 3, 3, "最迟交账", record=3)
    whole = api.solve(g, spec, spans=(fixed,))
    assert whole.status == "可行" and whole.schedule.windows[1] == api.Interval(1, 3)
    assert whole.problem.last_receipt == receipt.receipt_id
    assert whole.schedule.forced == {2: 3}
    # A dependency may point to an explicit requirement rather than an action label.
    gates = plan(
        [
            step(deadline="第4章"),
            step("归档", routes=[["要求3"]], deadline="第4章") | {"依据": ["记录1"]},
        ],
        3,
    )
    assert api.solve(gates, spec, spans=(fixed,)).schedule.windows[1].high == 3
    later = api.Span(1, 0, 4, None, "第四章才查到")
    conflict = api.solve(g, spec, spans=(fixed, later))
    assert conflict.status == "无解"
    assert any(e.basis.record == 3 for e in conflict.schedule.cycle)
    assert conflict.problem.fingerprint != whole.problem.fingerprint
    routes = plan([step(), step("交账", routes=[["结果:查账:1"], ["记录1"]])], 2)
    for graph, layout, extra in (
        (routes, spec, ()),
        (g, replace(spec, fixed=False), ()),
        (g, spec, ("同章容量",)),
    ):
        pending = api.solve(graph, layout, coupled=extra)
        assert pending.status == "待算" and pending.problem.coupled
        assert pending.lengths is pending.schedule is None
    with pytest.raises(ValueError):
        api.solve(g, spec, locked=(1500,))
    with pytest.raises(ValueError):
        api.solve(g, spec, spans=(replace(fixed, record=75),))


def test_case_D08_candidate_recount_and_actual_evidence_only(api, archive):
    actions, svc, receipt = archive
    g = svc.db.read(lambda c: actions.build(c, receipt.actual, 1, [step(deadline="第1章")]))
    spec = four(api)
    a = "船" * 1500
    b = "桥" * 1500
    assert api.solve(g, spec, candidate=a).status == "待算"
    missing = api.solve(g, spec, candidate=a, absent=(1,))
    assert missing.status == "无解" and missing.schedule.cycle
    short = api.solve(g, spec, candidate="船" * 1000, actual=((1, 1),))
    assert short.status == "可行" and short.lengths.witness[0] == 1000
    left, right = (api.solve(g, spec, candidate=x, actual=((1, 1),)) for x in (a, b))
    assert left.status == right.status == "可行"
    assert left.problem.fingerprint != right.problem.fingerprint
    assert left.lengths.witness == right.lengths.witness
    assert "船船" not in repr(left)
    assert (
        api.prepare(g, spec, candidate=a, actual=((1, 1),)).fingerprint == left.problem.fingerprint
    )
    with pytest.raises(ValueError):
        api.solve(g, spec, candidate=a, actual=((1, 1),), counter=lambda text: 3300)
    with pytest.raises(ValueError):
        api.solve(g, spec, candidate=a, actual=((1, 1),), last_receipt="wrong")
    with pytest.raises(ValueError):
        api.solve(g, spec, candidate=a, actual=((1, 2),))
    with pytest.raises(ValueError):
        api.solve(g, spec, candidate=a, actual=((1, 1),), absent=(1,))


def test_case_D08_direction_comes_from_verified_record_not_action_order(api, request, monkeypatch):
    from novel.memory.opening import Opening
    from novel.planning import actions
    from tests import test_commission_resolve as link
    from tests.test_opening_memory import commission, item

    first = "第8章许川须收到账册。"
    other = "沈禾须取回签条，比许川收到账册至少早两章。"
    records = [
        item(1, 1, first, "许川", "收到账册", "账册", kind="未来硬要求"),
        item(2, 1, other, "沈禾", "取回签条", "签条", kind="未来硬要求"),
        item(1, 2, "许川在码头。", "许川", "位于", "码头"),
    ]
    records[0]["适用时点或章位"]["叙述章位"] = "第8章"
    records[1]["关联事项"] = [
        dict(
            首项="收到账册",
            次项="取回签条",
            关系="差值",
            下界="2",
            上界="无界",
            单位="章",
            启用条件="未说明",
        )
    ]
    group = link.group

    def pair(rows, decision="保持不同"):
        if len(rows) == 2:
            edge = dict(
                来源候选号=2, 事项序号=1, 首项="1", 次项="2", 关系="差值", 时间锚="叙述章位"
            )
            return group(rows, "关联两项要求", relations=[edge])
        return group(rows, decision)

    monkeypatch.setattr(link, "group", pair)
    svc, store = commission(
        request,
        monkeypatch,
        records,
        [link.person(1, "许川"), link.person(2, "沈禾"), link.person(3, "许川", category="事项")],
        "保持不同",
    )
    s = Opening(svc, store).publish().actual
    arranged = [
        step("取回", deadline="第10章") | {"依据": ["要求2"], "执行者": ["实体2"]},
        step("交账", deadline="第10章") | {"依据": ["要求1"]},
    ]
    g = svc.db.read(lambda c: actions.build(c, s, 1, arranged))
    layout = api.Layout((6, 12), (api.Interval(1000, 4000),) * 12, (api.Interval(),) * 2)
    result = api.solve(g, layout)
    assert result.schedule.windows == {1: api.Interval(1, 6), 2: api.Interval(8, 8)}
    conflict = api.solve(g, layout, spans=(api.Span(1, 0, 7, None, "第七章拿到"),))
    assert conflict.status == "无解"
    traces = svc.db.read(lambda c: conflict.trace(c, store))
    assert {k: p[0].quote for k, p in traces.items()} == {1: first, 2: other}
    arranged[1]["依据"].append("要求2")
    ambiguous = svc.db.read(lambda c: actions.build(c, s, 2, arranged))
    assert api.solve(ambiguous, layout).problem.missing == ("待核落点:2",)
    assert api.solve(ambiguous, layout, placements=((2, 1),)).status == "可行"
