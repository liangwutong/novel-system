"""D09. An actual single-book commission goes through both planning roles."""

import pytest

from novel.bootstrap import config, intake
from novel.bootstrap.database import book_database
from novel.bootstrap.material import book_store
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.rights import Receiver
from novel.core.runtime import Scope
from novel.gateway.dispatch import DispatchError
from novel.memory.opening import Opening, planning
from novel.workflow.lease import LeaseService
from tests import test_commission_extract as first
from tests.test_commission_resolve import person
from tests.test_commission_verify import transport
from tests.test_gateway_approval import URLS
from tests.test_lease import Clock
from tests.test_library_fingerprint import fixture as fixture
from tests.test_opening_memory import commission, item
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_actions import step

pytestmark = pytest.mark.offline
ROLES = {
    "P01": Receiver("P01", "deepseek", "cn", 0, False, False),
    "P02": Receiver("P02", "deepseek", "cn", 0, False, False),
}
QUOTE = "沈禾须亲手将原账册交给许川。"
ACT = "沈禾亲手将原账册交给许川。"


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_project_root", lambda: tmp_path.resolve())
    base = tmp_path / "base.toml"
    base.write_text(
        'qwen_host="dashscope.aliyuncs.com"\n[endpoints]\n'
        + "".join(f'{k}="{v}"\n' for k, v in URLS.items())
    )
    cfg_file = tmp_path / "run.toml"
    cfg_file.write_text('space="replay"\nbudget_fen=100\npurposes=["summary","planning"]')
    cfg = config.load_config(cfg_file, base=base, environ={})
    clock = Clock()
    rt = build_runtime(
        cfg,
        replay=ReplayPorts(Scope(cfg.space, cfg.subject, cfg.fingerprint), clock, clock, clock.hit),
    )
    a, b, listing = tmp_path / "outline.txt", tmp_path / "note.txt", tmp_path / "list.json"
    a.write_text(first.FIRST + "\r\n" + first.SECOND)
    b.write_text(first.THIRD)
    listing.write_text('["note.txt"]')
    result = intake.submit(cfg, "申请", a, listing, tmp_path / "out", chapters=1, runtime=rt)
    book = result["book_id"]
    store = book_store(cfg, book)
    with book_database(cfg, book) as db:
        yield cfg, LeaseService(db, rt), store, clock


@pytest.fixture
def ready(request, monkeypatch):
    from novel.book import extract
    from novel.planning import book

    records = [
        item(1, 1, "沈禾持有原账册。", "沈禾", "持有", "原账册", day="开篇前"),
        item(2, 1, "原账册为原件。", "原账册", "为", "原件", day="开篇前"),
        item(1, 2, QUOTE, "沈禾", "交给", "原账册", kind="未来硬要求"),
    ]
    profiles = [
        person(1, "沈禾"),
        person(2, "原账册", "原件", "物件"),
        person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, profiles, "保持不同")
    opening = Opening(svc, store).publish()
    case = request.getfixturevalue("source")
    _, gw = first.connect(extract, case)
    return book, case, gw, opening.actual


def plan():
    a = step("交账", deadline="第1章", result=("交给",))
    a["行动"]["描述"] = ACT
    a["对象"] = ["实体2"]
    a["预期结果"][0].update(对象=["实体2"], 完成标准="许川收到原账册", 受众=["拟议人物:许川"])
    return dict(
        全书方向="渡口交账，船行传言就此终止。",
        分卷草案=[
            dict(
                首章=1,
                末章=1,
                篇幅=2300,
                起点="持有",
                经历="渡口候人",
                交接="验收完毕",
                关键行动=[a],
            )
        ],
        要求落实表=[
            dict(
                要求号=3,
                原句=QUOTE,
                行动="交账",
                结果项=1,
                起章=1,
                止章=1,
                准备章位=[],
                公开范围="未说明",
            )
        ],
        私有安排=[],
        未决项=[],
    )


def review():
    return dict(
        核对项=[
            dict(
                类别=kind,
                编号=n,
                原句=quote,
                计划落点="交账",
                必要前提=["须持原账册"],
                依据或待写位置="记录1",
                受影响范围="第1章",
                判定="成立",
                理由="本人持原件并递出",
            )
            for kind, n, quote in (("要求", 3, QUOTE), ("行动", 1, ACT))
        ],
        结论="可采用",
        处理范围=dict(
            适用范围="全书",
            受影响行动=[],
            受影响要求=[],
            断处="无",
            最小改处="无",
            待查事项=[],
            互斥原话=[],
        ),
    )


def send(ready, card, mode, answer, **options):
    book, case, gw, _ = ready
    agent = book.BookPlan(gw, case[2], ROLES, **options)
    (n,) = agent.schedule()
    assert agent.schedule() == (n,)
    job = agent.job(n)
    assert (job.schema.key.card, job.schema.key.mode) == (card, mode)
    frozen = gw.prepare(job).frozen
    replay, client = transport(case, n, frozen, answer)
    agent = book.BookPlan(client, case[2], ROLES, **options)
    result = agent.execute(n)
    assert result == agent.execute(n)
    replay.finish()
    assert len(replay.receipts()) == 1
    return agent


def test_case_D09_indexed_before_first_dispatch_and_compatible_with_old_scope(ready):
    book, case, gw, _ = ready
    worker = book.BookPlan(gw, case[2], ROLES)
    (n,) = worker.schedule()
    job = worker.job(n)
    assert "逐项重核" in job.blocks[-1].text and "先后关系" in job.blocks[-1].text
    old = dict(job.request.payload["scope"])
    del old["indexed"]
    legacy = worker._job(job.request.task_id, old, worker._inputs(), ())
    assert "逐项重核" not in legacy.blocks[-1].text
    assert gw.prepare(legacy).frozen.fingerprint != gw.prepare(job).frozen.fingerprint
    send(ready, "P01", "main", plan())
    bad = review()
    bad["核对项"][0]["判定"] = "可选"
    with pytest.raises(DispatchError) as rejected:
        send(ready, "P02", "book", bad)
    assert rejected.value.diagnostic == "wrong_judgment"


def test_case_D09_indexed_recheck_of_incomplete_review(ready):
    book, case, gw, _ = ready
    agent = send(ready, "P01", "main", plan())
    bad = review()
    bad["核对项"].pop()
    with pytest.raises(DispatchError) as rejected:
        send(ready, "P02", "book", bad)
    assert rejected.value.diagnostic == "incomplete_review"
    agent = book.BookPlan(gw, case[2], ROLES)
    (n,) = agent.schedule()
    job = agent.job(n)
    follow, packet = gw._reread_packet(
        job, gw.prepare(job).frozen.fingerprint, length=False, resolution=False
    )
    assert follow.attempt == 2 and job.schema.key == follow.schema.key
    for request in (job, follow):
        assert sum("逐条核对清单" in b.text for b in request.blocks) == 1
        assert any("待决项仅用" in b.text for b in request.blocks)
    assert packet.frozen.fingerprint != gw.prepare(job).frozen.fingerprint
    index = next(b for b in follow.blocks if "逐条核对清单" in b.text)
    assert ACT in index.text and QUOTE in index.text
    assert all(x not in index.text for x in ("可采用", "成立", "缺口"))
    replay, client = transport(case, n, packet.frozen, review())
    worker = book.BookPlan(client, case[2], ROLES)
    assert worker.execute(n) == worker.execute(n)
    replay.finish()
    assert worker.candidate().proposal == book.Proposal.model_validate(plan())
    assert len(replay.receipts()) == 1


def test_case_D09_independent_review_cannot_adopt_without_comparison(ready):
    book, (_, svc, store, _), gw, before = ready
    agent = send(ready, "P01", "main", plan())
    assert agent.status() == "review"
    with pytest.raises(ValueError):
        agent.candidate()
    (n,) = agent.schedule()
    job = agent.job(n)
    assert job.receiver == ROLES["P02"]
    assert any(b.text == QUOTE for b in job.blocks)
    agent = send(ready, "P02", "book", review())
    assert agent.status() == "comparison" and not agent.schedule()
    candidate = agent.candidate()
    assert candidate.trial.status == "可行"
    assert candidate.graph.actions[1].行动.描述 == ACT
    with pytest.raises(ValueError, match="comparison"):
        agent.adopt()
    assert gw.committer.current() == before
    assert svc.db.read(lambda c: planning(c, before)).records[0].subject == 1
    with pytest.raises(ValueError):
        svc.db.read(lambda c: book.results(c, before))
    assert not svc.db.read(lambda c: c.execute("SELECT * FROM action_bindings").fetchone())


@pytest.mark.parametrize("error", ["遗漏", "副本", "代交", "错章", "冒引", "伪结果", "漏亲手"])
def test_case_D09_rejects_false_landings(ready, error):
    data = plan()
    v = data["分卷草案"][0]
    a = v["关键行动"][0]
    if error == "遗漏":
        data["要求落实表"].clear()
    elif error == "副本":
        a["对象"] = a["预期结果"][0]["对象"] = ["拟议物件:副本"]
    elif error == "代交":
        a["执行者"] = ["拟议人物:船夫"]
    elif error == "伪结果":
        a["预期结果"][0]["完成标准"] = "许川收到副本"
    elif error == "漏亲手":
        a["行动"]["描述"] = "沈禾托人把原账册交给许川。"
    elif error == "错章":
        v["末章"] = 2
    else:
        data["要求落实表"][0]["原句"] = "交给许川。"
    with pytest.raises(DispatchError):
        send(ready, "P01", "main", data)
    assert ready[2].committer.current() == ready[3]


def test_case_D09_no_blanket_approval_even_if_model_says_approved(ready):
    send(ready, "P01", "main", plan())
    r = review()
    del r["核对项"][0]
    with pytest.raises(DispatchError):
        send(ready, "P02", "book", r)


def test_case_D09_split_owns_requirements_once_and_merge_restores_both_sides(ready):
    from novel.prompts.compile import Budget

    # Both full paragraphs would exceed the service window. The merged job still
    # fits because only exact approved sentences, rather than the filler, recur.
    def counter(route, text):
        return 10**7 if "阴。" in text and "雨。" in text else len(text.encode())

    budget = Budget(counter=counter)
    initial = plan()
    initial.update(分卷草案=[], 要求落实表=[], 未决项=[dict(适用范围="渡口", 内容="接账人待合并")])
    agent = send(ready, "P01", "main", initial, budget=budget)
    assert agent.status() == "batch"
    agent = send(ready, "P01", "main", plan(), budget=budget)
    (n,) = agent.schedule()
    merge = agent.job(n)
    assert [
        b.text for b in merge.blocks if b.slot == "委托" and b.text in ("沈禾持有原账册。", QUOTE)
    ] == ["沈禾持有原账册。", QUOTE]
    assert len([b for b in merge.blocks if b.slot == "分段计划"]) == 2
    assert all("阴。" not in b.text and "雨。" not in b.text for b in merge.blocks)
    agent = send(ready, "P01", "merge", plan(), budget=budget)
    assert agent.status() == "review"
    agent = send(ready, "P02", "book", review(), budget=budget)
    assert agent.candidate().graph.version == 1


def test_case_D09_reread_is_anchored_and_bounded(ready):
    send(ready, "P01", "main", plan())
    answer = review()
    answer["核对项"][0]["判定"] = "待查"
    answer["处理范围"].update(受影响要求=[3], 待查事项=[3])
    answer["结论"] = "待补证"
    agent = send(ready, "P02", "book", answer)
    assert agent.status() == "read"
    (n,) = agent.schedule()
    job = agent.job(n)
    assert any(b.text == first.SECOND for b in job.blocks)
    assert not any(b.text == first.FIRST for b in job.blocks)
    agent = send(ready, "P02", "book", answer)
    assert agent.status() == "blocked" and not agent.schedule()
    with pytest.raises(ValueError, match="approval_required"):
        agent.candidate()


def test_case_D09_local_change_gets_a_new_action_version_and_a_new_review(ready):
    send(ready, "P01", "main", plan())
    r = review()
    r["核对项"][1]["判定"] = "缺口"
    r["结论"] = "定点改计划"
    r["处理范围"].update(受影响行动=[1], 断处="收讫结果不可核", 最小改处="补入凭条")
    agent = send(ready, "P02", "book", r)
    assert agent.status() == "replan"
    fixed = plan()
    fixed["分卷草案"][0]["关键行动"][0]["预期结果"][0]["完成标准"] = "许川收到原账册后写下凭条"
    agent = send(ready, "P01", "replan", fixed)
    with pytest.raises(ValueError):
        agent.candidate()
    agent = send(ready, "P02", "book", review())
    candidate = agent.candidate()
    assert candidate.graph.version == 2 and candidate.source == 3
    assert candidate.proposal.model_dump() == fixed


@pytest.fixture
def checked(ready, comparison_for):
    _, (cfg, svc, store, _), _, _ = ready
    port = comparison_for(store, svc.book, cfg.subject)
    send(ready, "P01", "main", plan())
    return send(ready, "P02", "book", review(), comparison=port)


def test_case_D09_atomic_adoption_and_recovery(ready, checked, monkeypatch):
    from novel.core.runtime import Phase
    from novel.workflow import graph

    book, (_, svc, store, clock), gateway, before = ready

    def stop(event):
        if event.phase == Phase.AFTER_WRITE:
            raise InterruptedError

    clock.pause = stop
    with pytest.raises(InterruptedError):
        checked.adopt()
    assert gateway.committer.current() == before
    assert (
        svc.db.read(lambda c: c.execute("SELECT count(*) FROM action_bindings").fetchone()[0]) == 0
    )
    clock.pause = lambda event: None
    clock.seconds = 100
    success = checked.adopt()
    assert (
        success.actual.plan == 1 and success.actual.memory == 1 and success.actual.last_chapter == 0
    )
    assert checked.status() == "adopted" and not checked.schedule()
    resumed = book.BookPlan(gateway, store, ROLES)
    with monkeypatch.context() as patch:
        patch.setattr(store, "read", lambda *_: pytest.fail("receipt should not re-read materials"))
        assert resumed.adopt() == success
    received = svc.db.read(lambda c: book.results(c, success.actual))
    assert received.receipt == success.receipt_id and (received.task,) == success.successors
    assert received.layout.ends == (1,) and received.proposal.model_dump() == plan()
    follow = svc.db.read(lambda c: graph.current(c, svc.book, received.task))
    assert follow["state"] == "ready" and follow["acceptance"] == "P03"
    assert svc.db.read(lambda c: planning(c, success.actual)) == svc.db.read(
        lambda c: planning(c, before)
    )
    with pytest.raises(ValueError, match="no_adopted_plan"):
        svc.db.read(lambda c: book.results(c, before))


def test_case_D09_no_commit_after_late_withdrawal(ready, checked, monkeypatch):
    from novel.library.review.rights import withdraw
    from novel.storage.commit import Conflict

    _, (_, svc, _, _), gateway, before = ready
    confirm = checked.comparison.confirm

    def revoke(material, result):
        assert confirm(material, result)
        withdraw(svc.db, svc.book, result.checked[0].stamp)
        return True

    monkeypatch.setattr(checked.comparison, "confirm", revoke)
    with pytest.raises(Conflict, match="lost_execution"):
        checked.adopt()
    assert gateway.committer.current() == before
    assert not svc.db.read(lambda c: c.execute("SELECT * FROM action_bindings").fetchone())


@pytest.mark.parametrize("outcome", ["fixed", "ignored", "removed", "stuck"])
def test_case_D09_future_condition_needs_a_reviewed_plan_not_a_fact(ready, outcome):
    data, audit = plan(), review()
    after = step("核账", deadline="第1章", result=("核对",))
    after["依据"] = ["拟议"]
    after["前提"] = [[dict(引用="结果:交账:1", 条件="许川已经收到原账册")]]
    data["分卷草案"][0]["关键行动"].append(after)
    item = dict(audit["核对项"][1], 编号=2, 计划落点="核账", 原句=after["行动"]["描述"])
    audit["核对项"].append(item)
    worker = send(ready, "P01", "main", data)
    assert worker.trial().status == "待算"
    (number,) = worker.schedule()
    assert "只核查" in "".join(b.text for b in worker.job(number).blocks)
    if outcome == "ignored":
        worker = send(ready, "P02", "book", audit)
        assert worker.status() == "blocked" and not worker.schedule()
        with pytest.raises(ValueError, match="approval_required"):
            worker.candidate()
        return
    fix = dict(
        audit,
        结论="定点改计划",
        核对项=[*audit["核对项"][:-1], dict(item, 判定="缺口")],
        处理范围=dict(audit["处理范围"], 受影响行动=[2], 最小改处="保留交账前提，清除重复条件"),
    )
    worker = send(ready, "P02", "book", fix)
    assert worker.status() == "replan"
    if outcome == "removed":
        after["前提"] = []
        with pytest.raises(DispatchError):
            send(ready, "P01", "replan", data)
        return
    if outcome == "fixed":
        after["前提"][0][0]["条件"] = "无"
    else:
        after["前提"][0][0]["条件"] = "许川确认自己仍持有原账册"
    worker = send(ready, "P01", "replan", data)
    if outcome == "stuck":
        assert worker.status() == "pending" and not worker.schedule()
        return
    assert worker.status() == "review" and worker.trial().status == "可行"
    worker = send(ready, "P02", "book", audit)
    assert worker.candidate().graph.actions[2].前提[0][0].引用 == "结果:交账:1"


def test_case_D09_unproven_coupling_is_not_an_approval(ready):
    data = plan()
    a = data["分卷草案"][0]["关键行动"][0]
    a["前提"] = [[dict(引用="记录1", 条件="持有状态未变")]]
    agent = send(ready, "P01", "main", data)
    assert agent.status() == "pending" and not agent.schedule()
    trial = agent.trial()
    assert trial.status == "待算" and trial.problem.coupled
    with pytest.raises(ValueError, match="approval_required"):
        agent.adopt()


def test_case_D09_an_empty_comparison_library_never_authorizes(checked):
    checked.comparison.sources = ()
    with pytest.raises(ValueError, match="comparison_unconfirmed"):
        checked.adopt()
    assert checked.gateway.committer.current().plan == 0


def test_case_D09_wrong_subject_cannot_check_another_books_candidate(ready, comparison_for):
    _, (_, svc, store, _), gateway, before = ready
    send(ready, "P01", "main", plan())
    port = comparison_for(store, svc.book, "另一用户")
    agent = send(ready, "P02", "book", review(), comparison=port)
    with pytest.raises(ValueError, match="comparison_subject"):
        agent.adopt()
    assert gateway.committer.current() == before


def test_case_D09_story_unit_plans_a_complete_arc_from_the_signed_commission(request, monkeypatch):
    submit = intake.submit

    def standalone(*args, **options):
        options.update(form="独立故事单元", target_chars=12000, chapters=None)
        return submit(*args, **options)

    monkeypatch.setattr(intake, "submit", standalone)
    book, case, gw, _ = request.getfixturevalue("ready")
    worker = book.BookPlan(gw, case[2], ROLES)
    (n,) = worker.schedule()
    job = worker.job(n)
    material = gw.prepare(job).compiled.user
    assert "独立故事单元" in material and "全篇预期约12000字" in material
    assert "在单元内写完关键选择及其后果" in material
    assert "保留长篇发展空间" not in material and "全篇一个交付单元" not in material


def test_case_D09_story_unit_cannot_adopt_layout_that_cannot_reach_export(request, monkeypatch):
    from novel.book import STORY_UNIT
    from novel.gateway.dispatch import DispatchError

    submit = intake.submit

    def standalone(*args, **options):
        options.update(form=STORY_UNIT, target_chars=45000, chapters=None)
        return submit(*args, **options)

    monkeypatch.setattr(intake, "submit", standalone)
    ready = request.getfixturevalue("ready")
    book, case, gw, before = ready
    value = plan()
    first = value["分卷草案"][0]
    value["分卷草案"].append(dict(first, 首章=2, 末章=10, 关键行动=[], 篇幅=41000))
    with pytest.raises(DispatchError) as err:
        send(ready, "P01", "main", value)
    assert err.value.diagnostic == "single_unit_required"
    assert gw.committer.current() == before
    worker = book.BookPlan(gw, case[2], ROLES)
    (n,) = worker.schedule()
    job = worker.job(n)
    original = gw.prepare(job)
    assert "仅设一个卷" in original.compiled.user
    assert "45000" in original.compiled.user
    _, follow = gw._reread_packet(job, original.frozen.fingerprint, length=False, resolution=False)
    value["分卷草案"].pop()
    first.update(末章=10, 篇幅=46000)
    replay, client = transport(case, n, follow.frozen, value)
    agent = book.BookPlan(client, case[2], ROLES)
    assert agent.execute(n) and agent.status() == "review"
    replay.finish()
