"""D10. One admitted book, one adopted direction and exactly one dispatchable chapter."""

from copy import deepcopy

import pytest

from novel.bootstrap import intake
from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from tests import test_planning_book as parent
from tests.test_commission_verify import transport
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source

pytestmark = pytest.mark.offline
ROLES = {"P03": Receiver("P03", "deepseek", "cn", 0, False, False), "P02": parent.ROLES["P02"]}


@pytest.fixture
def opened(request, monkeypatch, comparison_for):
    from novel.planning import volume

    kind = getattr(request, "param", "one")
    total = {"one": 1, "three": 3, "four": 4, "later": 5, "far": 4}[kind]
    submit = intake.submit

    def submit_book(*args, **kwargs):
        kwargs["chapters"] = total
        return submit(*args, **kwargs)

    monkeypatch.setattr(intake, "submit", submit_book)
    case = request.getfixturevalue("ready")
    _, (cfg, svc, store, _), _, _ = case
    comparison = comparison_for(store, svc.book, cfg.subject)
    plan = parent.plan()
    v = plan["分卷草案"][0]
    v["末章"] = min(total, 4)
    if kind == "far":
        v["关键行动"][0]["最迟核对处"] = "第4章"
        plan["要求落实表"][0].update(起章=4, 止章=4)
    if kind == "later":
        second = deepcopy(v)
        second.update(首章=5, 末章=5)
        second["关键行动"][0]["最迟核对处"] = "第5章"
        v.update(关键行动=[], 交接="到约定渡口")
        plan["分卷草案"].append(second)
        plan["要求落实表"][0].update(起章=5, 止章=5, 准备章位=[2])
    parent.send(case, "P01", "main", plan)
    result = parent.send(case, "P02", "book", parent.review(), comparison=comparison).adopt()
    return volume, case, comparison, result.actual


def draft(opened, count=1, *, prep=False):
    _, case, _, _ = opened
    from novel.memory.opening import planning

    svc = case[1][1]
    receipt = svc.db.read(lambda c: planning(c, case[3]).receipt)
    parts = []
    for n in range(1, count + 1):
        a = parent.plan()["分卷草案"][0]["关键行动"][0]
        if n != 1 or prep:
            a["行动"].update(简称=f"查验{n}", 描述=f"沈禾查验渡船{n}号的名册")
            a["依据"] = ["记录1"]
            a["最迟核对处"] = f"第{n}章"
            a["预期结果"][0].update(动作="查验", 完成标准=f"查清{n}号船")
        targeted = n == (2 if prep else 1)
        if targeted and not prep:
            a["依据"].append("上案:1:1:1")
        match = [dict(责任号=1, 行动=a["行动"]["简称"])] if targeted else []
        parts.append(dict(章号=n, 有序行动=[a], 承接=match))
    return dict(
        真实起点=dict(来源="开篇", 收据=receipt, 依据记录=[1], 依据原句=["沈禾持有原账册。"]),
        本卷问题与各方选择=dict(
            问题="要不要把账册交出去", 各方=[dict(主体="实体1", 选择="赴约", 代价="误船")]
        ),
        近期行动=parts,
        远期条件=[],
        私有披露安排=[dict(命题="船主等着结账", 允许受众=["实体1"], 解除条件="抵达")],
        预期卷末=dict(阶段结果=["船行复航"], 未完目标=[], 后续可用条件=[]),
    )


def review(data):
    report = parent.review()
    base = report["核对项"][0]
    base["计划落点"] = next(
        (x["行动"] for chapter in data["近期行动"] for x in chapter["承接"]), "责任1"
    )
    report["核对项"] = [base]
    for i, ch in enumerate(data["近期行动"], 1):
        a = ch["有序行动"][0]["行动"]
        report["核对项"].append(dict(base, 类别="行动", 编号=i, 原句=a["描述"], 计划落点=a["简称"]))
    report["处理范围"]["适用范围"] = "第1卷"
    return report


def send(opened, host, data, mode=None):
    module, (_, source, gateway, _), comparison, _ = opened
    worker = module.VolumePlan(gateway, source[2], ROLES, comparison=comparison)
    (step,) = worker.schedule()
    assert worker.schedule() == (step,)
    job = worker.job(step)
    assert job.schema.key.card == host
    assert job.schema.key.mode == (mode or ("volume" if host == "P02" else "main"))
    replay, client = transport(source, step, gateway.prepare(job).frozen, data)
    worker = module.VolumePlan(client, source[2], ROLES, comparison=comparison)
    result = worker.execute(step)
    assert worker.execute(step) == result
    replay.finish()
    return worker


@pytest.mark.parametrize(
    ("opened", "window"), [("one", (1,)), ("four", (1, 2, 3))], indirect=["opened"]
)
def test_case_D10_adoption_exposes_only_the_next_position(opened, window):
    module, (_, (_, svc, store, _), gw, _), _, before = opened
    data = draft(opened, len(window))
    agent = send(opened, "P03", data)
    assert agent.status() == "review" and agent.trial().status == "可行"
    with pytest.raises(ValueError):
        agent.adopt()
    agent = send(opened, "P02", review(data))
    assert agent.candidate().proposal.model_dump() == data
    with pytest.raises(ValueError, match="comparison_required"):
        module.VolumePlan(gw, store, ROLES).adopt()
    success = agent.adopt()
    assert success == module.VolumePlan(gw, store, ROLES).adopt()
    assert success.actual.plan == before.plan + 1 and success.actual.memory == before.memory
    value = svc.db.read(lambda c: module.results(c, success.actual))
    assert value.window == window and value.receipt == success.receipt_id
    assert value.graph.version == 2 and value.graph.data.parents == [1]
    assert value.proposal.预期卷末.阶段结果 == ["船行复航"]
    entry = svc.db.read(lambda c: module.next_chapter(c, success.actual, 1))
    assert entry.task == success.successors[0] and entry.requirements == (3,)
    assert entry.actions[0].行动.描述 == parent.ACT and entry.ending
    assert svc.db.read(lambda c: graph.current(c, svc.book, entry.task)["acceptance"]) == "F03"
    for chapter in (0, 2, 3):
        with pytest.raises(ValueError):
            svc.db.read(lambda c, chapter=chapter: module.next_chapter(c, success.actual, chapter))
    with pytest.raises(ValueError):
        svc.db.read(lambda c: module.results(c, before))
    assert (
        svc.db.read(
            lambda c: c.execute("SELECT count(*) FROM tasks WHERE chapter IS NOT NULL").fetchone()[
                0
            ]
        )
        == 1
    )


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_D10_preserves_preparation_without_claiming_a_delivery(opened):
    module, (_, (_, svc, _, _), _, _), _, _ = opened
    data = draft(opened, 3, prep=True)
    send(opened, "P03", data)
    agent = send(opened, "P02", review(data))
    success = agent.adopt()
    entry = svc.db.read(lambda c: module.next_chapter(c, success.actual, 1))
    assert not entry.ending and not entry.requirements and not entry.preparations
    assert svc.db.read(lambda c: graph.current(c, svc.book, entry.task)["acceptance"]) == "P07"
    assert entry.volume.window == (1, 2, 3)
    assert entry.volume.proposal.近期行动[1].承接[0].责任号 == 1


@pytest.mark.parametrize("fault", ["假起点", "假收据", "多派", "漏承接", "换对象", "类别并列"])
def test_case_D10_invalid_projection_never_adopts(opened, fault):
    data = draft(opened)
    ch = data["近期行动"][0]
    if fault == "假起点":
        data["真实起点"]["依据原句"] = ["船行复航"]
    elif fault == "假收据":
        data["真实起点"]["收据"] = "999"
    elif fault == "多派":
        data["近期行动"].append(dict(ch, 章号=2))
    elif fault == "漏承接":
        ch["承接"] = []
    elif fault == "换对象":
        ch["有序行动"][0]["对象"] = ["拟议物件:抄本"]
    else:
        ch["有序行动"][0]["可改范围"]["类别"] = ["重现", "多线"]
    with pytest.raises(DispatchError):
        send(opened, "P03", data)
    assert opened[1][2].committer.current() == opened[3]


BODY = "许川把原账册揣进怀里，沈禾转头去找船主。"


def lock_one(opened, data):
    """Use U05 and a real, isolated final source. No chapter verification is inferred."""
    from dataclasses import replace

    from novel.core.material import Domain, Kind, RecordRef, Request, Source
    from novel.core.runtime import LogicalKey
    from novel.storage.commit import Change
    from novel.storage.sqlite.sources import register

    module, (_, (_, svc, store, _), gateway, _), _, _ = opened
    send(opened, "P03", data)
    approved = send(opened, "P02", review(data)).adopt()
    b = svc.book
    root = approved.successors[0]
    final = Source(Domain.FINAL, b, 1, 1)
    pair = tuple(store.put(final, k, BODY.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    req = Request(
        b, "planning", root, "卷测锁1", approved.actual, dict(final=[1, 1, pair[1].sha256])
    )
    owner = svc.claim(
        root, "D10", LogicalKey(f"{b}.task", "planning", "root", "test_lock", "main", root)
    )

    def write(c, s):
        register(c, store, *pair)
        graph.report(c, b, root, pair[1].sha256)
        graph.approve(c, b, root)
        graph.seal(c, b, (root,))
        after = replace(s, snapshot_id="locked1", last_chapter=1, memory=s.memory + 1)
        child = c.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0]
        graph.add(
            c,
            b,
            "planning",
            (graph.Task(child, "plan", after.snapshot_id, "滚动窗口", "P03.rolling", chapter=2),),
        )
        return Change(after, (RecordRef(b, "章", 1, 1),), successors=(child,))

    return gateway.committer.lock(req, guard=svc.guard(owner, req), write=write)


@pytest.mark.parametrize("opened", ["four"], indirect=True)
def test_case_D10_roll_checks_receipt_and_only_merges_the_missing_position(opened):
    module, (_, case, gateway, _), _, _ = opened
    _, svc, store, _ = case
    approved = draft(opened, 3)
    locked = lock_one(opened, approved)

    def slide(receipt, stale=()):
        return svc.db.read(lambda c: module.roll(c, locked.actual, receipt, invalidated=stale))

    with pytest.raises(ValueError, match="wrong_lock"):
        slide("999")
    current = slide(locked.receipt_id)
    assert current.window == (2, 3, 4) and current.missing == (4,)
    assert slide(locked.receipt_id, (2,)).missing == (2, 4)
    worker = module.RollingPlan(gateway, store, ROLES, receipt=locked.receipt_id)
    assert worker.schedule() == (1,)
    job = worker.job(1)
    assert job.schema.key.mode == "rolling"
    assert any(b.text == BODY for b in job.blocks)
    answer = draft(opened, 4)
    answer["真实起点"] = dict(来源="末场", 收据=locked.receipt_id, 依据记录=[1], 依据原句=[BODY])
    with pytest.raises(ValueError, match="not_a_gap"):
        current.merge(module.Proposal.model_validate(answer))
    answer["近期行动"] = answer["近期行动"][-1:]
    current = worker._inputs()  # Resolve the last locked paragraph before testing origin checks.
    assert current.last.quote == BODY
    assert any("仍交分卷六栏" in block.text for block in job.blocks)
    with pytest.raises(ValueError, match="真实起点"):
        module.Proposal.model_validate({"近期行动": answer["近期行动"]})
    proposal = module.Proposal.model_validate(answer)
    for field, value in (
        ("本卷问题与各方选择", dict(answer["本卷问题与各方选择"], 问题="另开一条航线")),
        ("私有披露安排", []),
        ("预期卷末", dict(answer["预期卷末"], 阶段结果=["封港"])),
    ):
        with pytest.raises(ValueError, match="changed_fixed_plan"):
            current.merge(module.Proposal.model_validate(answer | {field: value}))
    for field, value in (("收据", "999"), ("依据记录", [2]), ("依据原句", ["将来才会发生"])):
        wrong = proposal.真实起点.model_copy(update={field: value})
        with pytest.raises(ValueError, match="wrong_start"):
            current.merge(proposal.model_copy(update={"真实起点": wrong}))
    with pytest.raises(ValueError, match="changed_reservation"):
        current.merge(
            module.Proposal.model_validate(
                answer | {"远期条件": [dict(责任号=1, 准备结果="交账", 最迟核对章=4)]}
            )
        )
    replay, client = transport(case, 1, gateway.prepare(job).frozen, answer)
    other = module.RollingPlan(client, store, ROLES, receipt=locked.receipt_id)
    ref = other.execute(1)
    assert worker.execute(1) == ref and not worker.schedule()
    replay.finish()
    merged = worker.candidate()
    assert merged.ref == ref and merged.receipt == locked.receipt_id
    assert [x.章号 for x in merged.proposal.近期行动] == [2, 3, 4]
    assert [x.model_dump() for x in merged.proposal.近期行动[:2]] == approved["近期行动"][1:]
    assert gateway.committer.current() == locked.actual
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM volume_adoptions").fetchone()[0]) == 1
    )
    drift = module.RollingPlan(gateway, store, ROLES, receipt=locked.receipt_id, invalidated=(2,))
    with pytest.raises(ValueError, match="stale_volume"):
        drift.candidate()


@pytest.mark.parametrize("opened", ["one"], indirect=True)
def test_case_D10_no_rolling_through_the_boundary(opened):
    module, (_, (_, svc, _, _), _, _), _, _ = opened
    locked = lock_one(opened, draft(opened))
    with pytest.raises(ValueError, match="actual_handoff_required"):
        svc.db.read(lambda c: module.roll(c, locked.actual, locked.receipt_id))


@pytest.mark.parametrize("opened", ["three"], indirect=True)
def test_case_D10_no_new_request_for_an_intact_window(opened):
    module, (_, (_, svc, store, _), gateway, _), _, _ = opened
    locked = lock_one(opened, draft(opened, 3))
    worker = module.RollingPlan(gateway, store, ROLES, receipt=locked.receipt_id)
    assert not worker.schedule()
    assert not svc.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM volume_steps WHERE parent=?", (locked.successors[0],)
        ).fetchone()
    )


@pytest.mark.parametrize("opened", ["far"], indirect=True)
def test_case_D10_remote_required_action_cannot_be_dropped_at_the_window_edge(opened):
    data = draft(opened, 3, prep=True)
    data["近期行动"][1]["承接"] = []
    data["远期条件"] = [dict(责任号=1, 准备结果="原册完好带到渡口", 最迟核对章=4)]
    agent = send(opened, "P03", data)
    assert agent.trial().schedule.forced[1] == 4
    report = review(data)
    verified = send(opened, "P02", report)
    assert verified.candidate().proposal.远期条件[0].最迟核对章 == 4


@pytest.mark.parametrize(
    "field,value",
    [
        ("场合", "密室"),
        ("场合", "不限"),
        ("保留边界", "无"),
        ("保留边界", "只交付即可"),
        ("可变处", "执行人和整个安排"),
        ("执行者", True),
    ],
)
def test_case_D10_protected_terms_cannot_be_redefined_in_volume(opened, field, value):
    data = draft(opened)
    a = data["近期行动"][0]["有序行动"][0]
    if field == "场合":
        a["预期结果"][0]["场合"] = value
    else:
        a["可改范围"][field] = value
    with pytest.raises(DispatchError, match="schema_error"):
        send(opened, "P03", data)
    assert opened[1][2].committer.current() == opened[3]
