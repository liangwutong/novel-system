"""One real adopted planning chain and controller replays for alternative prerequisites."""

import json
from hashlib import sha256

import pytest

from novel.gateway.dispatch import DispatchError
from tests import test_planning_chapter as chapter
from tests import test_planning_volume as volume
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import ordinary_first as ordinary_first
from tests.test_impact_loss import ordinary_first as transferred  # noqa: F401
from tests.test_impact_loss import planned as loss_planned  # noqa: F401
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as window_plan  # noqa: F401
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline
later = pytest.mark.parametrize("opened", ["later"], indirect=True)


def terms(groups, prefix):
    return [[dict(引用=f"{prefix}{v}", 条件="无") for v in group] for group in groups]


@pytest.fixture(autouse=True)
def alternatives(request, monkeypatch, released):
    if getattr(request, "param", ()) is None:
        from tests import test_impact_loss as sample

        original = sample.window

        def changed(*args, **kwargs):
            data = original(*args, **kwargs)
            second = data["近期行动"][1]["有序行动"][0]
            second["依据"] = ["记录1"]
            second["前提"].append([dict(引用="结果:查验1:1", 条件="无")])
            return data

        monkeypatch.setattr(sample, "window", changed)
        return "loss_planned"
    upper, local = getattr(request, "param", (("2", "1"), ("2", "1")))
    draft, propose = volume.draft, chapter.proposal
    send = volume.parent.send

    def signed(case, host, mode, data, *args, **kwargs):
        if host == "P01" and len(data["分卷草案"]) == 1:
            data["分卷草案"][0]["关键行动"][0]["前提"] = terms(upper, "记录")
        return send(case, host, mode, data, *args, **kwargs)

    monkeypatch.setattr(volume.parent, "send", signed)

    def build(*args, **kw):
        data = draft(*args, **kw)
        data["近期行动"][0]["有序行动"][0]["前提"] = terms(upper, "记录")
        if not upper and len(data["近期行动"]) >= 3:
            confirmed = dict(引用="结果:查验2:1", 条件="无")
            data["近期行动"][2]["有序行动"][0]["前提"] = [
                [confirmed, dict(引用="记录1", 条件="无")],
                [confirmed],
            ]
        return data

    def detail(*args):
        p = propose(*args)
        p["必要结果及依据"][0]["前提"] = terms(local, "M")
        if local == ("2",):
            # Only M2 can satisfy this version. It requires a scene-specific ruling.
            scene = p["场次与候选材料编号"][0]
            scene["候选材料号"] = [*scene["候选材料号"], "M2"]
        return p

    report = chapter.report

    def review(data, judgments=()):
        result = report(data, judgments)
        if local == ("2",):
            result["核对项"].append(
                dict(
                    result["核对项"][0],
                    类别="待决项",
                    编号=len(judgments) + 1,
                    原句="M2的原句是否在本场已成立且可随本场叙述？",
                    计划落点="第1场",
                    判定="已解决",
                    依据或待写位置="M2",
                    理由="原账册为原件。沈禾持有的原件在现场可见。",
                )
            )
        return result

    monkeypatch.setattr(chapter, "report", review)

    monkeypatch.setattr(volume, "draft", build)
    monkeypatch.setattr(chapter, "proposal", detail)
    return "window_plan"


@pytest.fixture
def planned(request, alternatives):
    return request.getfixturevalue(alternatives)


@pytest.mark.parametrize("alternatives", [(("12",), ("1", "2"))], indirect=True)
@later
def test_case_D12_routes_cannot_split_parent_and(opened, request):
    with pytest.raises(DispatchError) as err:
        request.getfixturevalue("planned")
    assert err.value.diagnostic == "lost_precondition"
    svc = opened[1][1][1]
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapter_plan_adoptions").fetchone())


@pytest.mark.parametrize(
    "alternatives", [(("1", "2"), ("1",)), (("1", "2"), ("2",))], indirect=True
)
@later
def test_case_D12_routes_may_narrow_to_one(opened, planned):
    from novel.planning.chapter.entrance import approved_records

    worker, material = planned
    result = worker.adopt()
    assert result == worker.adopt()
    plan = material[1][1].db.read(lambda c: material[0].results(c, result.actual))
    assert len(plan.graph.routes[1]) == 1
    chosen = plan.graph.routes[1][0][0].source
    assert chosen in {1, 2}
    # The candidate pool persists for the planner. Only a scene verdict
    # grants the writer the additional private sentence.
    assert plan.entrance == (2,)
    assert approved_records(plan, 1, 1) == ({2} if chosen == 2 else set())


@pytest.mark.parametrize(
    "visible, result",
    [
        (["M1", "M2"], ["M1", "M2"]),
        (["M3", "M4"], ["M3", "M4"]),
        (["M1", "M3"], "missing_scene_proof"),
        (["M1", "M2", "M3"], "wrong_scene_proof"),
        (["M2"], "missing_scene_proof"),
    ],
)
def test_case_D12_routes_review_one_complete_scene_witness(visible, result):
    from types import SimpleNamespace as Box

    from novel.planning.chapter.entrance import checks

    inputs = Box(
        records={f"M{n}": n for n in range(1, 5)},
        entrance={n: frozenset() for n in range(1, 5)},
        start=[],
    )
    action = Box(前提=[[Box(引用=x["引用"]) for x in g] for g in terms(("12", "34"), "M")])
    p = Box(
        场次与候选材料编号=[Box(候选材料号=["A1", *visible])],
        questions=lambda: (),
        actions=lambda: (action,),
    )
    if isinstance(result, str):
        with pytest.raises(ValueError, match=result):
            tuple(checks(inputs, p))
    else:
        assert [key for _, _, key, _ in checks(inputs, p)] == result


@later
def test_case_D12_routes_scene_and_order_need_same_witness(opened, request, monkeypatch):
    # M2 is unconditional but absent. Only M1 was offered, with an extra unproved condition.
    propose = chapter.proposal

    def conditioned(*args):
        p = propose(*args)
        routes = p["必要结果及依据"][0]["前提"]
        assert routes == terms(("2", "1"), "M")
        assert "M2" not in p["场次与候选材料编号"][0]["候选材料号"]
        routes[1].append(dict(引用="M1", 条件="须确认仍有效"))
        return p

    monkeypatch.setattr(chapter, "proposal", conditioned)
    with pytest.raises(DispatchError) as err:
        request.getfixturevalue("planned")
    assert err.value.diagnostic == "missing_scene_proof"
    svc = opened[1][1][1]
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapter_plan_adoptions").fetchone())


@later
def test_case_E08_routes_recover_selected_witness(opened, ordinary_case):
    from novel.commit.publish import Publisher
    from novel.memory.replay import Replay
    from novel.verify.review.ledger import Chain

    gate, req = ordinary_case
    state = gate.confirm(req)
    assert len(state.plan.graph.routes[1]) == 2
    packet = gate.db.read(lambda c: Chain(c, gate.store, gate.snapshot, state.plan.task).context)
    assert json.loads(packet.premises[1])["本场采用"] is False
    assert json.loads(packet.premises[2])["本场采用"] is True
    assert gate.confirm(req).plan.receipt == state.plan.receipt
    sent = state.candidate.manifest["calls"][0]["origins"]["blocks"]

    assert sha256("沈禾持有原账册。".encode()).hexdigest() in {h for _, _, h in sent}
    assert sha256("原账册为原件。".encode()).hexdigest() not in {h for _, _, h in sent}
    receipt = Publisher(gate).submit(req)
    assert Replay(gate.release.gateway.service, gate.store).resume().receipt == receipt


@pytest.mark.parametrize("alternatives", [(("12",), ("1", "2"))], indirect=True)
def test_case_D10_routes_cannot_split_parent_and(opened):
    data = volume.draft(opened)
    data["近期行动"][0]["有序行动"][0]["前提"] = terms(("1", "2"), "记录")
    with pytest.raises(DispatchError):
        volume.send(opened, "P03", data)
    assert opened[1][2].committer.current() == opened[-1]


@pytest.mark.parametrize("alternatives", [(("1", "2"), ("1",))], indirect=True)
def test_case_D10_routes_accept_subset_not_all_alternatives(opened):
    data = volume.draft(opened)
    data["近期行动"][0]["有序行动"][0]["前提"] = terms(("1",), "记录")
    volume.send(opened, "P03", data)
    adopted = volume.send(opened, "P02", volume.review(data)).adopt()
    plan = opened[1][1][1].db.read(lambda c: opened[0].results(c, adopted.actual))
    (route,) = plan.graph.routes[1]
    assert [d.source for d in route] == [1]


@pytest.mark.parametrize(
    "groups,visible,admitted",
    [
        (("12",), (1, 2), True),
        (("12",), (1,), False),
        (("1", "2"), (1,), True),
        (("1", "2"), (2,), True),
        (("12", "34"), (1, 4), False),
        (("12", "34"), (1, 3, 4), True),
    ],
)
def test_case_D13_routes_never_pool_partial_evidence(groups, visible, admitted):
    from types import SimpleNamespace as Box

    from novel.planning.actions import Action, Dependency
    from novel.writing.release.projection import _actions
    from tests.test_planning_actions import step

    action = Action.model_validate(step(routes=[[f"记录{n}" for n in row] for row in groups]))
    routes = tuple(tuple(Dependency(int(n), "无") for n in row) for row in groups)
    scene = Box(候选材料号=["A1"])
    plan = Box(
        graph=Box(actions={1: action}, routes={1: routes}),
        proposal=Box(场次与候选材料编号=[scene]),
        position=Box(requirements=[], bans=[]),
    )
    args = (plan, scene, {"实体1": "沈禾", "实体2": "船行"}, {}, {}, set(visible))
    if admitted:
        assert "封存旧本" in _actions(*args)[0]
    else:
        with pytest.raises(ValueError, match="missing_premise"):
            _actions(*args)


@pytest.mark.parametrize("alternatives", [((), ())], indirect=True)
@later
def test_case_E14_routes_recover_original_number_after_seam(
    opened, first_lock, library, monkeypatch
):
    from tests.test_continue_runner import flow, story

    run, script = story(opened, first_lock, library)
    proposal = script.queue[9][1]
    paths = proposal["必要结果及依据"][0]["前提"]
    paths[0][1]["引用"] = "M1"
    comparison = flow.samples.comparison
    used = []

    def inspect(packet):
        if packet.aggregate.candidate.chapter == 3:
            used.append([i for i, v in packet.premises.items() if json.loads(v)["本场采用"]])
        return comparison(packet)

    monkeypatch.setattr(flow.samples, "comparison", inspect)
    state = run.run(through=3)
    assert state.snapshot.last_chapter == 3 and not script.queue
    assert used == [[2]]
    assert run.run(through=3).receipt == state.receipt


def test_case_D11_routes_accept_one_complete_branch_only():
    from types import SimpleNamespace as Box

    from novel.planning.actions import Action, Dependency
    from novel.planning.ending.protocol import prerequisites
    from tests.test_planning_actions import step

    action = Action.model_validate(step(routes=[["记录1", "记录2"], ["记录3", "记录4"]]))
    routes = tuple(tuple(Dependency(int(n), "无") for n in row) for row in ("12", "34"))
    plan = Box(volume=Box(graph=Box(actions={1: action}, routes={1: routes})), actions=[action])
    needs = [Box(行动="查账", 依据记录=n) for n in range(1, 5)]
    prerequisites(plan, needs[2:])
    with pytest.raises(ValueError, match="missing_precursor"):
        prerequisites(plan, needs[1:3])


def test_case_E08_routes_planned_order_does_not_replace_real_occurrence():
    from types import SimpleNamespace as Box

    from novel.commit.preflight.events import _precedence
    from novel.core.material import Span
    from novel.planning.actions import Action, Dependency, ResultRef
    from tests.test_planning_actions import step

    source = Action.model_validate(step("开柜", result=("取回",)))
    later = Action.model_validate(step("交账", routes=[["结果:开柜:1"]], result=("交付",)))
    graph = Box(
        snapshot=Box(book_id="渡口"),
        version=3,
        actions={1: source, 2: later},
        routes={1: (), 2: ((Dependency(ResultRef("渡口", 3, 1, 1), "无"),),)},
    )
    upper = Box(
        duties=[],
        graph=Box(actions={}, version=2),
        book=Box(graph=Box(actions={})),
        proposal=Box(近期行动=[Box(章号=1, 承接=[])]),
    )
    plan = Box(
        chapter=1, graph=graph, position=Box(volume=upper, actions=[source, later], requirements=[])
    )
    chain = Box(context=Box(routes=((2, 1),), scenes=()))
    graph.memory = Box(records=[])
    changes = {i: Box(source=Box(spans=(Span(i, 0, 3),))) for i in (1, 2)}
    _precedence(plan, chain, {}, {(1, 1): (1,), (2, 1): (2,)}, changes, None)
    for invalid in ({(2, 1): (2,)}, {(1, 1): (2,), (2, 1): (1,)}, {(1, 1): (1,), (2, 1): (1,)}):
        with pytest.raises(ValueError, match="unproved_precursor"):
            _precedence(plan, chain, {}, invalid, changes, None)

    chain.context.scenes = (
        dict(起段=1, 止段=1, 时点=2),
        dict(起段=2, 止段=2, 时点=1),
    )
    _precedence(plan, chain, {}, {(1, 1): (2,), (2, 1): (1,)}, changes, None)
    with pytest.raises(ValueError, match="unproved_precursor"):
        _precedence(plan, chain, {}, {(1, 1): (1,), (2, 1): (2,)}, changes, None)

    from novel.memory.transfer import Interest

    chain.context.scenes = ()
    graph.routes[2] = ((Dependency(8, "无"),),)
    graph.memory.records = [Box(id=8, action="持有", subject=1, target=2, negative="否")]
    end = (1, 1, 1)
    view = Box(
        periods=[Interest("实体2", "持有", "实体1", end=end)],
        events={end: changes[1]},
        in_transit={},
    )
    _precedence(plan, chain, {}, {(2, 1): (1,)}, changes, view)
    with pytest.raises(ValueError, match="unconfirmed_holding"):
        _precedence(plan, chain, {}, {(2, 1): (2,)}, changes, view)


@pytest.mark.parametrize("alternatives", [None], indirect=True)
@later
def test_case_E14_lost_holding_allows_other_attested_route(opened, request):
    from novel.commit.publish import Publisher
    from novel.planning import impact, volume
    from novel.planning.chapter import continuation
    from novel.workflow.continue_book import advance

    gate, req = request.getfixturevalue("transferred")
    lock = Publisher(gate).submit(req)
    _, (_, (_, svc, store, _), gw, _), _, _ = opened

    def check(c):
        slide = volume.roll(c, lock.actual, lock.receipt_id)
        actions = slide.keep[0].有序行动
        cue = continuation.read(c, store, lock.actual, lock.receipt_id, actions=actions)
        report = impact.read(c, store, lock.actual, lock.receipt_id, cue=cue)
        g = slide.previous.graph
        assert 1 not in cue.holdings
        assert report.terms[g.version, 2, 1, 1].status == "失效"
        assert report.require(g, 2) == 2
        independent = actions[0].model_copy(update={"前提": [actions[0].前提[1]]})
        with pytest.raises(ValueError, match="unconfirmed_holding"):
            continuation.read(c, store, lock.actual, lock.receipt_id, actions=[independent])

    svc.db.read(check)
    outcome = advance(gw, store, lock.receipt_id)
    assert outcome.successors and advance(gw, store, lock.receipt_id) == outcome

    from novel.planning.volume import rolling

    def check_reuse(c):
        slide = rolling.load_slide(c, lock.actual, lock.receipt_id, store, ())
        original = slide.previous.proposal.近期行动[1].有序行动[0]
        pending = slide.keep[0].有序行动[0]
        assert original.依据 == ["记录1"] and len(original.前提) == 2
        assert pending == original.model_copy(update={"前提": [], "依据": ["拟议"]})
        assert slide.settled[0] == lock.receipt_id and slide.settled[1]
        cue = continuation.read(c, store, lock.actual, lock.receipt_id)
        # An independent citation cannot be deleted by consuming another branch.
        both = original.model_copy(update={"依据": ["记录1", "记录2"]})
        assert rolling._carry(cue, both).依据 == ["记录2"]
        retained = original.model_copy(update={"前提": original.前提[:1]})
        assert rolling._carry(cue, retained) == retained
        return slide.basis

    assert svc.db.read(check_reuse) == svc.db.read(check_reuse)


def test_case_N09_owner_must_be_supported_independently_of_possession():
    from types import SimpleNamespace as Box

    from novel.memory.continuity import Continuity
    from novel.memory.transfer import Interest
    from novel.planning.impact import _initial

    record = Box(subject=1, target=2, action="所有", negative="否", state="已核", replaced_by=None)
    view = Box(periods=[Interest("实体2", "持有", "实体1")], in_transit={})
    chain = Continuity(
        (), Box(view=view, unresolved=()), None, (0, 0, 0), (), (), (), (record,), frozenset()
    )
    assert _initial(chain, record, "无").status == "待证"
    view.periods.append(Interest("实体2", "所有", "实体1"))
    assert _initial(chain, record, "无").status == "满足"
