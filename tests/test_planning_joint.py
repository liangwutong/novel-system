"""H04. Integer schedules for actual approved commissions, with independent witnesses."""

from dataclasses import replace

import pytest

from novel.planning.bounds import Interval as I
from novel.planning.bounds import Layout, Span, prepare
from tests.test_commission_extract import source as source
from tests.test_planning_actions import archive as archive
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline


@pytest.fixture
def plan(archive):
    from novel.planning import joint

    actions, svc, receipt = archive

    def build(*, routes=(), deadline="未定", ambiguous=False):
        items = [step(deadline=deadline), step("交账", routes=routes, deadline="未定")]
        if not ambiguous:
            items[0]["依据"] = ["记录1"]
        return svc.db.read(lambda c: actions.build(c, receipt.actual, 1, items))

    return joint, build


def layout(n=6):
    return Layout((3, n), (I(1000, 3000),) * n, (I(), I()), I(1000, 15000), fixed=False)


def test_case_H04_joint_volume_boundary_and_frozen_prefix(plan):
    j, build = plan
    graph = build()
    spec = layout()
    spans = (Span(1, 0, 3, 3, "第三章查到"), Span(2, 1, 2, None, "隔开一个完整章位"))
    kw = dict(spans=spans)
    terms = j.Terms(events=(j.Event(2, volume=2, first=True),))
    fixed = j.solve(graph, replace(spec, fixed=True), terms, **kw)
    assert fixed.status == "无解" and not fixed.witness
    result = j.solve(graph, spec, terms, **kw)
    assert result.status == "可行"
    w = result.witness
    assert w.ends[0] >= 4 and w.events[1].chapter == w.ends[0] + 1
    p = prepare(graph, spec, **kw)
    assert j.verify(graph, p, terms, w)
    assert not j.verify(graph, p, terms, replace(w, ends=(3, 6)))
    assert result.current(p, terms)
    assert not result.current(replace(p, last_receipt="changed"), terms)
    assert not result.current(p, replace(terms, chosen_ends=(3, 6)))
    locked = dict(
        snapshot=replace(graph.snapshot, last_chapter=4),
        locked=(1200, 1500, 1000, 1100),
        last_receipt="四章",
        actual=((1, 3), (2, 4)),
    )
    assert j.solve(graph, spec, terms, **kw, **locked).status == "无解"
    retried = j.solve(graph, spec, replace(terms, chosen_ends=(3, 6)), **kw)
    assert retried.status == "无解" and retried.return_to == "方案"


def test_case_H04_mutually_exclusive_routes_and_two_clocks(plan):
    j, build = plan
    g = build(routes=[["结果:查账:1"], ["记录1"]])
    fixed = replace(layout(), fixed=True)
    a = j.Event(1, day=I(3, 3), duration=I(1, 1))
    b = j.Event(2, day=I(4, 4), known=I(5, 5), reveal=I(6, 6))
    d = j.Gap("day", 2, 1, 2, None, "两日后", when=(2, 1))
    terms = j.Terms(events=(a, b), gaps=(d,))
    spans = (Span(1, 0, 1, 1, "开篇"), Span(2, 1, 1, 1, "次章交账"))
    r = j.solve(g, fixed, terms, spans=spans)
    assert r.status == "可行" and r.witness.events[1].route == 2
    assert (r.witness.events[1].known, r.witness.events[1].reveal) == (5, 6)
    forced = replace(terms, chosen=((2, 1),))
    assert j.solve(g, fixed, forced, spans=spans).return_to == "方案"
    moved = replace(terms, events=(a, replace(b, day=I(5, 5))), chosen=((2, 1),))
    assert j.solve(g, fixed, moved, spans=spans).status == "可行"
    # An alternative-only action consumes neither the former volume nor its story day.
    optional = replace(terms, events=(replace(a, when=(2, 1)), b))
    # A mandatory relative anchor to an inactive action is not a legal landing.
    assert j.solve(g, fixed, optional, spans=spans).status == "无解"
    conditional = replace(
        optional, gaps=(d, j.Gap("chapter", 2, 1, 1, 1, "若查账则次章交账", when=(2, 1)))
    )
    assert not j.solve(g, fixed, conditional, spans=spans[:1]).witness.events[0].active


def test_case_H04_chapter_domain_is_provisional_and_timeout_is_not_proof(plan, monkeypatch):
    j, build = plan
    g = build()
    spec = replace(layout(), book=I(1, 1), chapters=(I(1000, 3000),) * 5 + (I(1234, 1234),))
    terms = j.Terms(chapters=I(2), events=(j.Event(2, volume=2),))

    def fixed(n):
        return dict(spans=(Span(2, 0, n, n, "指定交接"),))

    r = j.solve(g, spec, terms, **fixed(9))
    assert r.status == "可行" and r.witness.ends[-1] >= 9
    assert len(r.witness.words) == r.witness.ends[-1]
    assert r.witness.words[5] == 1234
    assert 1234 not in r.witness.words[6:]
    assert j.verify(g, prepare(g, spec, **fixed(9)), terms, r.witness)
    assert j.solve(g, spec, terms, **fixed(13)).status == "待算"
    assert j.solve(g, spec, replace(terms, chapters=I(2, 12)), **fixed(13)).status == "无解"
    prior = j.solve(g, spec, terms, **fixed(5))
    seen = []

    def timeout(problem, seconds, previous):
        seen.append(seconds)
        return "待算", None

    monkeypatch.setattr(j, "_attempt", timeout)
    assert j.solve(g, spec, terms, previous=prior.witness, **fixed(5)).status == "可行"
    assert seen == [5, 30]
    assert j.solve(g, spec, terms, previous=prior.witness, **fixed(6)).status == "待算"


def test_case_H04_soft_words_bind_the_actual_prefix_but_never_close_an_action_window(plan):
    j, build = plan
    g = build()
    spec = Layout((4, 8), (I(1800, 5000),) * 8, (I(), I()), I(0, 20000), fixed=False)
    args = dict(
        snapshot=replace(g.snapshot, last_chapter=5),
        locked=(2500,) * 5,
        last_receipt="章五",
        actual=((1, 3),),
        absent=(2,),
    )
    terms = j.Terms()
    for size in (3, 3900, 4200, 27000):
        candidate = "账" * size
        ok = j.solve(g, spec, terms, candidate=candidate, **args)
        assert ok.status == "可行"
        w = ok.witness
        p = prepare(g, spec, candidate=candidate, **args)
        assert w.words[:6] == (*args["locked"], size)
        assert j.verify(g, p, terms, w)
        assert not j.verify(g, p, terms, replace(w, words=(2499, *w.words[1:])))
        assert not j.verify(g, p, terms, replace(w, words=(*w.words[:5], size + 1, *w.words[6:])))
        assert j.verify(g, p, terms, replace(w, words=(*w.words[:6], 1, 100000)))
        assert not ok.current(prepare(g, spec, candidate="船" * size, **args), terms)
    # A real chapter-six deadline is still missed if the sixth draft omits the action.
    fixed = (Span(2, 0, 6, 6, "指定第六章"),)
    missed = j.solve(g, spec, candidate="账" * 3, spans=fixed, **args)
    assert missed.status == "无解" and missed.return_to == "候选"
    assert j.solve(g, spec, coupled=("无依据容量",), **args).status == "待算"


def test_case_H04_obligation_cannot_be_disabled_with_its_selected_path(plan):
    j, build = plan
    graph = build(ambiguous=True, routes=[["结果:查账:1"], ["记录1"]])
    alt = j.Terms(events=(j.Event(1, when=(2, 1)),), chosen=((2, 2),))
    # The same optional action is harmless when it is not the selected hard landing.
    assert j.solve(graph, layout(), alt, placements=((3, 2),)).status == "可行"
    assigned = j.solve(graph, layout(), alt, placements=((3, 1),))
    assert assigned.status == "无解" and assigned.return_to == "方案"
    assert j.solve(graph, layout(), alt).status == "待算"


def test_case_H04_original_order_and_anchored_days_cannot_be_relabelled(archive):
    from novel.book.resolve.protocol import Condition
    from novel.planning import joint as j

    actions, svc, receipt = archive
    graph = svc.db.read(
        lambda c: actions.build(
            c, receipt.actual, 1, [step() | {"依据": ["记录1"]}, step("交账") | {"依据": ["要求3"]}]
        )
    )
    c = Condition(3, 1, 1, 3, "先于", "无界", None, "无界", None, "章", "无", "叙述章位")
    graph.memory = replace(graph.memory, conditions=(c,))
    terms = j.Terms(events=(j.Event(1, order=I(1, 1)), j.Event(2, order=I(2, 2))))
    spans = (Span(1, 0, 1, 1, "第一章查账"), Span(2, 0, 1, 1, "第一章交账"))
    ok = j.solve(graph, layout(), terms, spans=spans)
    assert ok.status == "可行", ok.reasons
    wrong = replace(terms, events=(j.Event(1, order=I(3, 3)), j.Event(2, order=I(2, 2))))
    bad = j.solve(graph, layout(), wrong, spans=spans)
    assert bad.status == "无解" and bad.reasons == ("记录3",)
    days = replace(
        c, relation="差值", lhs=3, rhs=1, low_state="有界", low=2, unit="天", anchor="故事日"
    )
    graph.memory = replace(graph.memory, conditions=(days,))
    limits = j.Terms(events=(j.Event(1, day=I(5, 5)), j.Event(2, day=I(6, 6))))
    assert j.solve(graph, layout(), limits).status == "无解"
    graph.memory = replace(graph.memory, conditions=(replace(days, anchor="另一个历法"),))
    fake = replace(limits, gaps=(j.Gap("chapter", 1, 0, 1, 1, "记录3关联1", record=3),))
    assert j.solve(graph, layout(), fake).status == "待算"


def test_case_H04_branch_activation_requires_positive_evidence(archive):
    from novel.planning import joint as j

    actions, svc, receipt = archive
    b = step("交账", routes=[["记录1"]])
    b["前提"][0][0]["条件"] = "船已靠岸"
    g = svc.db.read(
        lambda c: actions.build(c, receipt.actual, 1, [step() | {"依据": ["记录1"]}, b])
    )
    assert j.solve(g, layout()).status == "待算"
    assert j.solve(g, layout(), j.Terms(excluded=((2, 1, 1),))).status == "无解"
    assert j.solve(g, layout(), j.Terms(proved=((2, 1, 1),))).status == "可行"


def test_case_H04_joint_windows_match_enumerated_integer_partitions(plan):
    from itertools import product

    j, build = plan
    graph = build()
    for low, high, distance in product((2, 4), (3, 5), (1, 2, 4)):
        spec = Layout((2, 4), (I(1, 2),) * 4, (I(low, 6), I(1, high)), I(6, 6), fixed=False)
        terms = j.Terms(events=(j.Event(2, volume=2, first=True),))
        spans = (Span(1, 0, 1, 1, "开场查账"), Span(2, 1, distance, None, "交接须等"))
        # Enumerate chapter partitions only. Varying volume and book estimates cannot
        # change the feasible set once the required actions are fixed.
        allowed = {end for end in range(1, 4) if end >= distance}
        result = j.solve(graph, spec, terms, spans=spans)
        if allowed:
            assert result.status == "可行" and result.witness.ends[0] in allowed
            assert result.witness.events[1].chapter == result.witness.ends[0] + 1
        else:
            assert result.status == "无解"
        for end in range(1, 4):
            selected = replace(terms, chosen_ends=(end, 4))
            forced = j.solve(graph, spec, selected, spans=spans)
            assert (forced.status == "可行") == (end in allowed)
