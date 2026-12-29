"""D07. Exercise the exact same opening publication as the planning consumer."""

from copy import deepcopy
from dataclasses import replace

import pytest

from novel.core.material import RecordRef, Request
from novel.core.runtime import LogicalKey
from novel.memory.opening import Opening, planning
from novel.storage.commit import Change, Committer
from novel.workflow import graph as tasks
from tests.test_commission_extract import source as source
from tests.test_commission_resolve import person
from tests.test_opening_memory import commission, item

pytestmark = pytest.mark.offline


@pytest.fixture
def archive(request, monkeypatch):
    from novel.planning import actions
    from tests import test_commission_verify as verify

    records = [
        item(1, 1, "沈禾守在码头。", "沈禾", "看守", "码头", day="开篇前"),
        item(2, 1, "第3章前船行不得公布账目。", "船行", "公布", "账目", kind="禁令"),
        item(1, 2, "沈禾须亲手交出账册。", "沈禾", "交出", "账册", kind="未来硬要求"),
    ]
    records[1]["原称与内容"]["性质"] = "要求"
    # D04 must read the ban independently before D06's usual comparison.
    send = verify.send
    ban = records[1]["段号与原句"][0]["原句"]
    monkeypatch.setattr(verify, "NEGATIVE", ban)

    def compare(module, case, gateway, mode, reply):
        reading = dict(独读=[dict(段号=1, 必要含义=ban, 仍可有的读法=[])])
        send(module, case, gateway, "independent", reading)
        return send(module, case, gateway, mode, reply)

    monkeypatch.setattr(verify, "send", compare)
    profiles = [
        person(1, "沈禾"),
        person(2, "船行", category="势力"),
        person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, profiles, "保持不同")
    receipt = Opening(svc, store).publish()
    return actions, svc, receipt


def step(label="查账", *, routes=(), deadline="第3章", result=("封存旧本", "取回新账")):
    return dict(
        行动=dict(简称=label, 描述="在渡口" + label),
        执行者=["实体1"],
        对象=["拟议物件:新账"],
        预期结果=[
            dict(
                对象=["拟议物件:新账"], 动作=t, 完成标准=t + "已有凭据", 场合="渡口", 受众=["实体2"]
            )
            for t in result
        ],
        前提=[[dict(引用=v, 条件="无") for v in branch] for branch in routes],
        最迟核对处=deadline,
        依据=["记录1", "要求3"],
        可改范围=dict(
            办法=True, 对象=False, 执行者=False, 可变处="递交办法", 保留边界="须亲手", 类别="普通"
        ),
    )


def test_case_D07_model_schema_is_common_and_closed():
    from novel.gateway.schema import ReplySchema, StrictModel
    from novel.planning.actions import Action
    from novel.prompts import RoundKey

    class Scope(StrictModel):
        关键行动: list[Action]

    for card in ("P01", "P03", "P07"):
        spec = ReplySchema(RoundKey(card), Scope)
        assert "预期结果" in spec.output_format
        assert "确需锁定自拟做法" in spec.output_format
    original = step()
    for key in original:
        with pytest.raises(ValueError):
            Action.model_validate({k: v for k, v in original.items() if k != key})
    with pytest.raises(ValueError):
        Action.model_validate(dict(original, 后续影响=["前提也许失效"]))


def test_case_D07_exact_dependency_alternatives_and_rollback(archive):
    api, svc, receipt = archive
    s = receipt.actual
    sequence = [
        step(deadline="先于:交账"),
        step("交账", routes=[["结果:查账:2"]], result=("交接",)),
        step("归档", routes=[["结果:交账:1", "记录1"], ["结果:查账:1"]]),
    ]
    sequence[2]["前提"][0][0]["条件"] = "收据未失效"
    g = svc.db.read(lambda c: api.build(c, s, 1, sequence, near=(1, 2, 3)))
    a, b, z = [api.ResultRef(s.book_id, 1, i, j) for i, j in ((1, 1), (1, 2), (2, 1))]
    assert g.outcomes[b].动作 == "取回新账"
    assert g.by_actor["实体1"] == (1, 2, 3) and g.by_target["拟议物件:新账"] == (1, 2, 3)
    assert g.deadlines == {2: 3, 3: 3} and g.before == {1: 2}
    assert g.reverse[b] == ((2, 1, 1),)
    assert g.blocked([a]) == ()
    assert g.blocked([b]) == (2,)
    assert g.blocked([a, b]) == (2, 3)
    assert not g.satisfied(3, {z, 1})
    assert g.satisfied(3, {z, 1}, proved={(3, 1, 1)})
    assert g.satisfied(3, {a}) and not g.satisfied(3, {b})
    assert not g.satisfied(2, {api.ResultRef("foreign", 1, 1, 2)})
    assert not g.satisfied(2, {api.ResultRef(s.book_id, 9, 1, 2)})
    assert g.satisfied(2, {b}) and not g.satisfied(2, {a})
    assert g.by_record[3] == (1, 2, 3)
    assert g.memory == svc.db.read(lambda c: planning(c, s))

    def abort(c):
        api.save(c, g)
        raise InterruptedError

    with pytest.raises(InterruptedError):
        svc.db.write(abort)
    with pytest.raises(ValueError, match="unknown_candidate"):
        svc.db.read(lambda c: api.load(c, s, 1))
    svc.db.write(lambda c: api.save(c, g))
    restored = svc.db.read(lambda c: api.load(c, s, 1))
    assert restored.digest == g.digest and restored.blocked([b]) == (2,)
    assert restored.routes == g.routes
    assert restored.memory == svc.db.read(lambda c: planning(c, s))


def test_case_D07_reject_cycle_ambiguity_missing_and_unsupported_evidence(archive):
    api, svc, receipt = archive
    s = receipt.actual

    def build(steps, **kw):
        return svc.db.read(lambda c: api.build(c, s, 1, steps, **kw))

    with pytest.raises(ValueError, match="action_cycle.*1.*2"):
        build([step(routes=[["结果:交账:1"]]), step("交账", routes=[["结果:查账:2"]])])
    for steps in (
        [step(), step("查账")],
        [step(), step("交账", routes=[["结果:查账:3"]])],
        [step(routes=[["结果:失踪:1"]])],
        [step(routes=[["记录2"]])],
        [step(routes=[["记录3"]])],
        [step(routes=[[]])],
        [step(deadline="先于:未知")],
        [step() | {"执行者": ["实体5"]}],
        [step() | {"执行者": ["拟议人物:沈禾"]}],
        [step() | {"依据": ["要求1"]}],
        [step() | {"依据": ["记录88"]}],
        [step() | {"依据": []}],
        [step() | {"执行者": ["拟议人物:林三"]}, step("后手") | {"对象": ["拟议物件:林三"]}],
    ):
        with pytest.raises(ValueError):
            build(steps)
    far = [step() | {"执行者": ["待证"]}]
    assert build(far).pending == (1,)
    with pytest.raises(ValueError, match="pending_near"):
        build(far, near=(1,))
    missing = step()
    missing["预期结果"][0]["完成标准"] = "待证"
    with pytest.raises(ValueError, match="pending_near"):
        build([missing], near=(1,))


def test_case_D07_private_goals_and_independent_questions(archive):
    api, svc, receipt = archive
    s = receipt.actual
    goal = dict(
        主体="实体1",
        事项="账目",
        时段="开篇",
        期望结果="取回",
        可支配条件="守渡",
        不可接受代价="泄密",
        让步条件="换封",
        性质="推测",
        依据=[],
        关联行动=["查账"],
    )
    goals = [goal, dict(goal, 主体="实体2", 期望结果="留档")]
    issue = dict(
        类别="长期问题",
        主体="实体1",
        对象=["实体2"],
        命题="沈禾正守在哪里",
        关联要求=[3],
        阶段="推进中",
        依据=[1],
        未决层次="位置",
        复查条件="卷末",
        预定落点="第3章",
        受众=["实体1"],
    )
    issues = [issue, dict(issue, 类别="读者关切", 关联要求=[])]

    def build():
        return svc.db.read(lambda c: api.build(c, s, 1, [step()], goals=goals, issues=issues))

    g = build()
    assert g.goals_by_topic["账目"] == (1, 2) and g.goals_by_subject["实体1", "开篇"] == (1,)
    assert g.goals[1].期望结果 != g.goals[2].期望结果 and g.by_motive[1] == (1,)
    assert g.requirements == (3,) and g.bans == (2,)
    progress = g.progress(released={2}, confirmed={("长期问题", 1): (1,)})
    assert progress == {
        ("要求", 3): "待办",
        ("长期问题", 1): "已解决",
        ("读者关切", 2): "推进中",
        ("禁令", 2): "已解除",
    }
    assert not any(r.kind == "授权" for r in g.memory.records)
    with pytest.raises(ValueError):
        g.progress(confirmed={("要求", 3): (3,)})
    with pytest.raises(ValueError, match="unconfirmed_outcome"):
        g.progress(confirmed={("要求", 3): (1,)})
    issue["阶段"] = "保留开放"
    with pytest.raises(ValueError, match="mandatory_open"):
        build()
    issue["阶段"] = "已解决"
    with pytest.raises(ValueError):
        build()
    assert svc.db.read(lambda c: planning(c, s)) == g.memory


def test_case_D07_parent_result_requires_active_adoption(archive):
    api, svc, receipt = archive
    s = receipt.actual

    def parent(c):
        for v in (1, 2):
            api.save(c, api.build(c, s, v, [step()]))

    svc.db.write(parent)
    child = step("交账", routes=[["上案:1:1:2"]])

    def follow(snapshot):
        return svc.db.read(lambda c: api.build(c, snapshot, 3, [child], parents=(1,)))

    with pytest.raises(ValueError, match="inactive_parent"):
        follow(s)

    def adopt(i, origin):
        # Use a separate local verification task. Never claim the real P01 task for a fixture.
        task = receipt.successors[0] + i
        run = "fixture" + str(i)

        def register(c):
            tasks.create(c, s.book_id, run, origin.snapshot_id)
            tasks.add(
                c,
                s.book_id,
                run,
                (tasks.Task(task, "fixture", origin.snapshot_id, "用例", "fixture"),),
            )

        svc.db.write(register)
        lease = svc.claim(
            task, "fixture", LogicalKey(s.book_id + ".task", run, "fixture", "bind", "main", 1)
        )
        req = Request(s.book_id, run, task, run, origin, {"version": i})

        def publish(c, current):
            if i == 1:
                graph = api.load(c, current, 1)
            else:
                graph = api.build(c, current, i, [step("新案")])
                api.save(c, graph)
            after = replace(current, snapshot_id="plan" + str(i), plan=current.plan + 1)
            api.bind(c, graph, "全书", after)
            tasks.report(c, s.book_id, task, graph.digest)
            tasks.approve(c, s.book_id, task)
            return Change(after, (RecordRef(s.book_id, "用例选案", i, 1),))

        return (
            Committer(svc.db, svc.runtime)
            .apply("fixture", req, guard=svc.guard(lease, req), write=publish)
            .actual
        )

    first = adopt(1, s)
    graph = follow(first)
    selected = api.ResultRef(s.book_id, 1, 1, 2)
    assert graph.reverse[selected] == ((1, 1, 1),)
    svc.db.write(lambda c: api.save(c, graph))
    other = deepcopy(child)
    other["前提"][0][0]["引用"] = "上案:2:1:2"
    with pytest.raises(ValueError):
        svc.db.read(lambda c: api.build(c, first, 4, [other], parents=(1, 2)))
    next_head = adopt(4, first)
    with pytest.raises(ValueError, match="inactive_parent"):
        follow(next_head)
    with pytest.raises(ValueError):
        svc.db.read(lambda c: api.load(c, next_head, 3))
    with pytest.raises(ValueError):
        svc.db.read(lambda c: api.load(c, replace(first, book_id="outside"), 3))


def test_case_D07_prior_promise_is_separate_from_actual_transfer(request, monkeypatch):
    from novel.planning import actions

    records = [
        item(1, 1, "沈禾在渡口承诺归还账册。", "沈禾", "承诺", "归还账册", day="第1日"),
        item(2, 1, "第2日沈禾归还账册。", "沈禾", "归还", "账册", day="第2日", kind="前史"),
        item(1, 2, "沈禾须亲自取得收条。", "沈禾", "取得", "收条", kind="未来硬要求"),
    ]
    profiles = [
        person(1, "沈禾"),
        person(2, "沈禾", category="事项"),
        person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, profiles, "保持不同")
    s = Opening(svc, store).publish().actual
    plan = step("取得收条", result=("取回收条",)) | {"依据": ["要求1", "要求3"]}
    plan["预期结果"][0]["受众"] = ["实体1"]
    g = svc.db.read(lambda c: actions.build(c, s, 1, [plan]))
    assert g.progress() == {("承诺", 1): "待办", ("要求", 3): "待办"}
    confirmed = {("承诺", 1): (2,)}
    assert g.progress(confirmed=confirmed) == {("承诺", 1): "已履行", ("要求", 3): "待办"}
    assert g.progress()["承诺", 1] == "待办"
