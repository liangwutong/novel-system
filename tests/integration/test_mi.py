"""MI. Recover a lost method on one locked book and reach the actual volume boundary."""

from copy import deepcopy

import pytest

from novel.bootstrap import intake
from novel.memory import continuity
from novel.planning import impact, volume
from novel.workflow import graph
from novel.workflow.continue_book import advance
from tests import test_continue_runner as runner
from tests import test_impact_loss as loss
from tests import test_switch_flow as switch
from tests.integration.mi.verify import CHAPTER, boundary
from tests.test_switch_flow import approved as approved
from tests.test_switch_flow import assigned as assigned
from tests.test_switch_flow import base as base
from tests.test_switch_flow import comparison_for as comparison_for
from tests.test_switch_flow import first_lock as first_lock
from tests.test_switch_flow import fixture as fixture
from tests.test_switch_flow import library as library
from tests.test_switch_flow import planned as planned
from tests.test_switch_flow import provisional as provisional
from tests.test_switch_flow import ready as ready
from tests.test_switch_flow import released as released
from tests.test_switch_flow import source as source
from tests.test_switch_flow import window_plan as window_plan

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("released")]

OPTION = "沈禾想把原账册讨回来自己翻，许川却用胳膊压住了账页。"
OTHER = "渡口另一个同名的船夫许川只摇了摇头。"
LINE = loss.CHECKED + loss.RECEIVED + OPTION + OTHER + "沈禾扶着栏杆目送渡船。"
SECOND = "许川摊开原账册，却不松手。沈禾就着那双手看第二行，查清2号船，转头目送渡船。"
THIRD = "沈禾隔着桌子对照原账册末行，查清3号船。三条记录都对上了，渡船驶出了河湾。"


@pytest.fixture
def opened(request, monkeypatch, comparison_for):
    owner = runner.volume.parent
    submit = intake.submit

    def four(*args, **kwargs):
        kwargs["chapters"] = 4
        return submit(*args, **kwargs)

    monkeypatch.setattr(intake, "submit", four)
    case = request.getfixturevalue("ready")
    _, (cfg, svc, store, _), _, _ = case
    comparison = comparison_for(store, svc.book, cfg.subject)
    plan = owner.plan()
    one = plan["分卷草案"][0]
    two = deepcopy(one)
    two.update(首章=4, 末章=4)
    two["关键行动"][0]["最迟核对处"] = "第4章"
    one.update(末章=3, 关键行动=[], 交接="核完三艘船的名册")
    plan["分卷草案"].append(two)
    plan["要求落实表"][0].update(起章=4, 止章=4, 准备章位=[2])
    owner.send(case, "P01", "main", plan)
    adopted = owner.send(case, "P02", "book", owner.review(), comparison=comparison).adopt()
    original = runner.drafting.proposal

    def goal(prepared):
        data = original(prepared)
        data["可选行动"] = [
            dict(选择="向许川讨回原账册自行翻阅", 适用条件="许川刚接过账册，还没登船")
        ]
        return data

    monkeypatch.setattr(runner.drafting, "proposal", goal)
    return volume, case, comparison, adopted.actual


@pytest.fixture
def ordinary_first(approved, library):
    _, case, s, _ = approved
    assert approved[3].proposal.可选行动[0].选择 == "向许川讨回原账册自行翻阅"
    flow = runner.flow
    opening = runner.action(loss.CHECKED, "沈禾", "原账册", "查验", "已查清", "查清1号船")
    opening["感知者"] = [dict(原称="沈禾", 所见所闻="查清1号船")]
    entries = [
        opening,
        loss.item(loss.RECEIVED),
        runner.action(OPTION, "沈禾", "原账册", "讨回", "未能取回", "许川仍压着账页"),
        runner.action(OTHER, "许川", "渡船", "摇头", "答应", "已同意带路"),
    ]
    doc = flow.setup_review(approved, LINE, entries).candidate
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    answer = flow.samples.comparison(packet)
    for issue, row in zip(packet.issues, answer["逐项裁定"], strict=True):
        if issue.target in ("行动1结果1", "行动1结果2"):
            row["依据"].append(dict(类型="变化", 编号=int(issue.target[-1])))
    frozen = audit.gateway.prepare(audit.job(1)).frozen
    tape, client = flow.pickup.transport(case, 1, frozen, answer)
    flow.audit(approved, client).execute(1)
    tape.finish()
    probe = loss.sample.compare.run(loss.overlap, approved, library, effective=loss.review.assessed)
    title = loss.sample.named(case, s, doc.version.text.sha256)
    service = loss.gate(approved, (audit.result(), probe, probe.run(), title), False)
    return service, service.prepare("一渡暂交").request


@pytest.fixture
def replan_case(first_lock, ordinary_first, approved):
    from novel.memory.correction import Doubt, prepare
    from novel.planning import replan
    from tests.test_correction_flow import reviewer, send

    gate, _ = ordinary_first
    snapshot = first_lock.actual
    read = gate.db.read

    def history(s):
        return read(lambda c: continuity.read(c, gate.store, s, receipt=first_lock.receipt_id))

    before = history(snapshot)
    take, loss_event, boatman = before.projection.events[1:]
    owner = next(p.entity for p in take.parties if p.role == "接收方")
    assert owner and before.holding(2, owner) == take
    assert loss_event.row.item.后态 == "未能取回" and loss_event.row.source.quote == OPTION
    assert boatman.row.item.后态 == "答应" and boatman.row.source.quote == OTHER
    assert [p.entity for p in boatman.parties if p.name == "许川" and p.role == "主体"] == [None]
    doubt = Doubt("误认", "同名船夫是否答应带路？", (boatman.event,), ((1, 1, 1),))
    case = read(lambda c: prepare(c, gate.store, snapshot, doubt))
    cite = dict(材料别号="M1", 段号=1, 引句=OTHER)
    corrected = runner.action(OTHER, "许川", "渡船", "摇头", "未表态", "只摇头")
    corrected["引句"] = [cite]
    reply = dict(
        旧判断="船夫答应带路",
        当时依据=[cite],
        新依据=[cite],
        已查范围=["M1"],
        解释="原文只证实船夫摇头，不能推知他答应带路。",
        受影响项=[],
        结论=dict(
            判定="需要更正",
            替代解释="只是摇头",
            适用时段="渡口当场",
            可见者=[],
            修订=dict(操作="重提", 变化=corrected, 发生日=0, 处置=dict(类型="更正")),
        ),
    )
    result = send(approved, gate, case, reply)
    assert reviewer(gate, case).execute() == result
    assert result.actual.memory == snapshot.memory + 1 and result.effect.kind == "更正"
    after = history(result.actual)
    assert after.frames == before.frames and after.holding(2, owner) == take
    assert history(snapshot).projection.events == before.projection.events
    revised = next(e for e in after.projection.events if e.event == boatman.event)
    assert revised.row.item.后态 == "未表态"
    assert [p.entity for p in revised.parties if p.name == "许川" and p.role == "主体"] == [None]
    selection = read(lambda c: replan.prepare(c, gate.store, result.actual, first_lock.receipt_id))
    assert selection and selection.lines[0].editable
    return gate, selection


def resumed(opened, library, adopted):
    from novel.workflow.continue_book.run import Continuation

    _, (_, case, _, _), comparison, _ = opened
    cfg, svc, store, _ = case
    script = runner.Stream(cfg, svc)
    script.store = store
    roles = {
        **runner.public.ROLES,
        **runner.volume.ROLES,
        **runner.drafting.ROLES,
        "V01": runner.flow.pickup.WHO,
        "V02": runner.flow.WHO,
    }

    def against(s, root):
        return runner.overlap.Overlap(
            svc,
            store,
            s,
            root,
            library.checks,
            (library.source,),
            background=library.background,
            effective=runner.review.assessed,
        )

    def titles(s, candidate):
        return runner.naming.policy((runner.titles, case, s), "序号")

    run = Continuation(script.gateway(), store, roles, comparison, policy=titles, against=against)
    plan = run.service.db.read(lambda c: volume.results(c, adopted.actual))
    for n, text in ((2, SECOND), (3, THIRD)):
        origin = f"查清{n - 1}号船"
        action = plan.graph.actions[n].model_dump()
        refs = ["A1", "M1"]
        answer = dict(
            起点原句=[dict(材料号="Z1", 原句=origin)],
            当章作用=f"核对第{n}艘渡船。",
            必要结果及依据=[dict(action, 依据=refs)],
            可选行动=[],
            后续保留事项=[],
            场次与候选材料编号=[
                dict(
                    视角="实体1",
                    停点="目送渡船",
                    候选材料号=[*refs, "Z1"],
                    新消息=[],
                    执笔待决项=[],
                )
            ],
        )
        check = runner.drafting.report(answer)
        check["处理范围"]["适用范围"] = f"第{n}章"
        if n == 2:
            row = runner.volume.parent.review()["核对项"][0]
            row.update(计划落点="查验2", 理由="借许川之手查名册，第4章的交账仍待完成。")
            check["核对项"].insert(0, row)
        script.expect("P07", "main", answer, origin, action["行动"]["描述"])
        script.expect("P02", "chapter", check, origin)
        script.expect(
            "P08",
            "main",
            dict(
                给主笔的任务=f"从{origin}接上，沈禾对着许川手中的原账册查验名册，查清{n}号船，写到目送渡船。"
            ),
            origin,
        )
        script.expect("W01", "main", runner.public.PASS)
        script.expect("W04", "main", text, origin)
        event = runner.action(text, "沈禾", "原账册", "查验", "查清", f"查清{n}号船")
        event["感知者"] = [dict(原称="沈禾", 所见所闻=f"查清{n}号船")]
        script.expect("V01", "main", runner.flow.pickup.answer(event), text)
        script.expect("V02", "compare", None)
    return run, script


def test_case_MI_three_chapters_one_replacement_one_handoff(
    first_lock, opened, library, approved, provisional
):
    gate, case, draft = provisional
    db = gate.db
    head = case.snapshot
    before = db.read(lambda c: volume.results(c, head))
    chain = db.read(lambda c: continuity.read(c, gate.store, head))
    report = db.read(lambda c: impact.read(c, gate.store, head, first_lock.receipt_id))
    assert before.window == (1, 2, 3) and before.book.layout.ends == (3, 4)
    assert report.failed == ((before.graph.version, 2),)
    failed = report.terms[before.graph.version, 2, 1, 1]
    assert failed.status == "失效"
    assert any(
        e.event in failed.evidence and e.row.source.quote == loss.RECEIVED
        for e in chain.projection.events
    )
    assert report.actions[before.graph.version, 3].status == "满足"
    assert tuple(draft.changes) == report.failed
    assert not advance(gate.release.gateway, gate.store, case.lock, boundary=True).successors
    decision = switch.decide(provisional, opened, approved)
    adopted = decision.adopt()
    assert decision.adopt() == adopted
    new = db.read(lambda c: volume.results(c, adopted.actual))
    assert all(new.graph.actions[i] == before.graph.actions[i] for i in (1, 3))
    assert new.graph.actions[2] == draft.changes[report.failed[0]]
    assert new.graph.actions[2].前提 == []
    assert before.graph.actions[2].前提 and "许川摊开原账册" in new.graph.actions[2].行动.描述
    assert db.read(lambda c: impact.read(c, gate.store, adopted.actual, case.lock)).failed == ()
    run, script = resumed(opened, library, adopted)
    done = run.run(boundary=True)
    assert done.stage == "F02" and len(done.frames) == 3 and not script.queue
    assert done.frames[0].version == chain.last.version
    assert db.read(lambda c: graph.current(c, gate.book, done.task)["state"]) == "ready"
    assert [k for (k, _), _, _ in script.calls] == CHAPTER * 2
    assert all(
        OTHER not in msg and "沈禾持有原账册。" not in msg
        for (k, _), msg, _ in script.calls
        if k in ("P08", "W04")
    )
    final = db.read(lambda c: continuity.read(c, gate.store, done.snapshot))
    take = next(e for e in final.projection.events if e.row.source.quote == loss.RECEIVED)
    receiver = next(p.entity for p in take.parties if p.role == "接收方")
    assert final.holding(2, receiver) == take
    assert [
        (e.row.item.后态, e.row.source.quote)
        for e in final.projection.events
        if e.row.source.quote == OTHER
    ] == [("未表态", OTHER)]
    assert any(d.status == "preparation" and d.chapter == 2 for d in final.duties)
    assert not any(d.status == "fulfilled" for d in final.duties)
    boundary(run, done, (LINE, SECOND, THIRD), replacements=1)
