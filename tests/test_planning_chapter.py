"""D12. Plan from D10 through P07/P02. D11 supplies a narrow, separately exercised contract."""

from types import SimpleNamespace

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.workflow import graph
from tests import test_planning_book as book
from tests import test_planning_volume as volume
from tests.test_commission_verify import transport
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for
from tests.test_planning_book import ready as ready
from tests.test_planning_book import source as source
from tests.test_planning_volume import opened as opened

pytestmark = pytest.mark.offline
ROLES = {"P07": Receiver("P07", "deepseek", "cn", 0, False, False), "P02": book.ROLES["P02"]}


@pytest.fixture
def prepared(opened, monkeypatch):
    from novel.planning import chapter

    _, (_, case, gw, _), comparison, before = opened
    parent = case[1].db.read(lambda c: book_version(c, before))
    later = len(parent.layout.ends) > 1
    data = volume.draft(opened, 3 if later else 1, prep=later)
    volume.send(opened, "P03", data)
    receipt = volume.send(opened, "P02", volume.review(data)).adopt()
    duties = ("交账｜许川收到原账册",)
    calls = []

    def approval(c, current, position):
        assert current == receipt.actual and position.ending and not later
        return SimpleNamespace(
            chapter=1, decision="准备终章", digest="c" * 64, requirements=(3,), duties=duties
        )

    def issue(c, current, after, position, version, confirmed):
        result = confirmed(c, current, after, version)
        assert result.requirements == (3,) and result.duties == duties
        assert result.words == position.length and after.plan == current.plan + 1
        assert all(len(s) == 64 for s in (result.digest, result.trial, result.review))
        assert graph.current(c, current.book_id, position.task)["state"] == "running"
        calls.append((version, after))
        return SimpleNamespace(digest="f" * 64)

    monkeypatch.setattr(chapter.materials.ending, "approval", approval)
    monkeypatch.setattr(chapter.materials.ending, "issue", issue)
    return chapter, case, gw, comparison, receipt.actual, calls, data


def book_version(c, before):
    from novel.planning.book import results

    return results(c, before)


def proposal(prepared):
    local = prepared[-1]["近期行动"][0]["有序行动"][0]
    terminal = local["行动"]["简称"] == "交账"
    refs = ["A1", "M1"] + (["R1"] if terminal else [])
    return dict(
        起点原句=[dict(材料号="M1", 原句="沈禾持有原账册。")],
        当章作用="让沈禾走到渡口亲历交接。",
        必要结果及依据=[dict(local, 依据=refs)],
        可选行动=[dict(选择="问起渡船", 适用条件="船夫在场")],
        后续保留事项=[],
        场次与候选材料编号=[
            dict(视角="实体1", 停点="目送渡船", 候选材料号=refs, 新消息=[], 执笔待决项=[])
        ],
    )


def question(text="先写沈禾伸手，还是先写许川等他？"):
    return dict(类别="写法选择", 关联号="A1", 问题=text, 影响="改变接账动作的叙述次序")


def report(data, judgments=()):
    result = book.review()
    result["处理范围"]["适用范围"] = "第1章"
    a = data["必要结果及依据"][0]["行动"]
    result["核对项"][-1].update(原句=a["描述"], 计划落点=a["简称"])
    if "R1" not in data["必要结果及依据"][0]["依据"]:
        result["核对项"] = result["核对项"][-1:]
    for i, verdict in enumerate(judgments, 1):
        q = data["场次与候选材料编号"][0]["执笔待决项"][i - 1]
        result["核对项"].append(
            dict(
                result["核对项"][0],
                类别="待决项",
                编号=i,
                原句=q["问题"],
                计划落点="第1场",
                判定=verdict,
                依据或待写位置="M1",
                理由="沈禾持有原账册。",
            )
        )
    return result


def send(prepared, card, reply):
    module, case, gw, port, *_ = prepared
    agent = module.ChapterPlan(gw, case[2], ROLES, comparison=port)
    (n,) = agent.schedule()
    assert agent.schedule() == (n,)
    job = agent.job(n)
    assert job.schema.key.card == card and job.chapter == 1
    assert job.schema.key.mode == ("main" if card == "P07" else "chapter")
    assert all("question_id" not in block.text for block in job.blocks)
    replay, client = transport(case, n, gw.prepare(job).frozen, reply)
    agent = module.ChapterPlan(client, case[2], ROLES, comparison=port)
    ref = agent.execute(n)
    assert agent.execute(n) == ref
    replay.finish()
    return agent


@pytest.mark.parametrize("opened", ["one", "later"], indirect=True)
def test_case_D12_empty_questions_and_conditional_terminal_issue(prepared):
    module, (_, svc, store, _), gw, _, before, calls, _ = prepared
    data = proposal(prepared)
    agent = send(prepared, "P07", data)
    with pytest.raises(ValueError):
        agent.adopt()
    agent = send(prepared, "P02", report(data))
    candidate = agent.candidate()
    assert candidate.graph.version == 3 and candidate.trial.status == "可行"
    with pytest.raises(ValueError, match="comparison_required"):
        module.ChapterPlan(gw, store, ROLES).adopt()
    result = agent.adopt()
    assert result.actual.memory == before.memory and result.actual.plan == before.plan + 1
    assert result == module.ChapterPlan(gw, store, ROLES).adopt()
    done = svc.db.read(lambda c: module.results(c, result.actual))
    assert done.version == 3 and done.chapter == 1 and done.task == result.successors[0]
    assert done.proposal.model_dump() == data and done.start == ("沈禾持有原账册。",)
    assert not done.pending and not done.questions
    assert bool(calls) == done.position.ending and len(calls) <= 1
    assert done.permit == ("f" * 64 if done.position.ending else None)
    task = svc.db.read(lambda c: graph.current(c, svc.book, done.task))
    assert task["acceptance"] == "P08" and task["state"] == "ready" and task["kind"] == "prepare"
    assert not svc.db.read(
        lambda c: c.execute("SELECT 1 FROM tasks WHERE acceptance='A01'").fetchone()
    )
    with pytest.raises(ValueError):
        svc.db.read(lambda c: module.results(c, before))


def test_case_D12_report_optional_question_before_first_writer(prepared):
    from ops.story_chapter import _read
    from ops.story_planning import _status

    _, (_, svc, store, _), *_ = prepared
    candidate = proposal(prepared)
    candidate["场次与候选材料编号"][0]["执笔待决项"] = [question()]
    send(prepared, "P07", candidate)
    chosen = send(prepared, "P02", report(candidate, ("可选",))).adopt()
    (root,) = chosen.successors
    info = svc.db.read(lambda c: _status(c, chosen.actual))
    assert info["stage"] == "D12"
    _, entry = svc.db.read(lambda c: _read(c, store, chosen.actual, unit=True))
    assert entry["stage"] == "E14_pending"
    for state in (info, entry):
        assert state["blocked"] == "pending_questions"
        assert state["resume_when"] == "question_handler_ready"
        assert state["task"] == root and state["next_role"] == "P08"
    assert svc.db.read(lambda c: graph.current(c, svc.book, root)["state"]) == "blocked"


def test_case_D12_nearby_questions_not_merged_and_optional_questions_park(prepared):
    module, (_, svc, _, _), _, _, _, _, _ = prepared
    p = proposal(prepared)
    p["场次与候选材料编号"][0]["执笔待决项"] = [
        question(),
        question("要先写许川等他还是先写伸手？"),
    ]
    send(prepared, "P07", p)
    rows = svc.db.read(
        lambda c: c.execute("SELECT * FROM chapter_questions ORDER BY question_id").fetchall()
    )
    assert len(rows) == 2 and all(x["state"] == "待核" for x in rows)
    assert [x["ordinal"] for x in rows] == [1, 2]
    answer = report(p, ("可选", "已解决"))
    answer["核对项"].reverse()
    agent = send(prepared, "P02", answer)
    actual = agent.adopt().actual
    done = svc.db.read(lambda c: module.results(c, actual))
    assert done.pending == (rows[0]["question_id"],)
    assert [q.state for q in done.questions] == ["可选", "已解决"]
    assert svc.db.read(lambda c: graph.current(c, svc.book, done.task)["state"]) == "blocked"


@pytest.mark.parametrize(
    "fault",
    ["越场", "错版", "承诺代交付", "假起点", "私有当消息", "擅改亲手", "捏造消息", "物件视角"],
)
def test_case_D12_bad_inputs_block_before_review(prepared, fault):
    p = proposal(prepared)
    scene = p["场次与候选材料编号"][0]
    if fault == "越场":
        p["场次与候选材料编号"].append(dict(scene, 候选材料号=["M2"], 执笔待决项=[question()]))
    elif fault == "错版":
        p["必要结果及依据"][0]["依据"] = ["上案:1:1:1", "M1", "R1"]
    elif fault == "承诺代交付":
        p["必要结果及依据"][0]["预期结果"][0]["完成标准"] = "承诺稍后将原账册交给许川"
    elif fault == "擅改亲手":
        p["必要结果及依据"][0]["行动"]["描述"] = "沈禾把原账册托人转交给许川。"
    elif fault == "捏造消息":
        scene["新消息"] = [dict(来源="A1", 听者=["实体1"], 可说范围="船主是失踪的兄长")]
    elif fault == "物件视角":
        scene["视角"] = "实体2"
    elif fault == "假起点":
        p["起点原句"][0]["原句"] = "船行已复航。"
    else:
        scene["新消息"] = [dict(来源="M9", 听者=["实体1"], 可说范围="船主要开船")]
    with pytest.raises(DispatchError):
        send(prepared, "P07", p)
    assert not prepared[-2] and prepared[2].committer.current() == prepared[4]


@pytest.mark.parametrize("fault", ["漏核", "硬缺口放行", "无根据已解决"])
def test_case_D12_review_must_cover_each_question_with_evidence(prepared, fault):
    p = proposal(prepared)
    p["场次与候选材料编号"][0]["执笔待决项"] = [question()]
    send(prepared, "P07", p)
    answer = report(p, ("硬缺口" if fault == "硬缺口放行" else "已解决",))
    if fault == "漏核":
        answer["核对项"].pop()
    if fault == "无根据已解决":
        answer["核对项"][-1]["依据或待写位置"] = "M9"
    with pytest.raises(DispatchError):
        send(prepared, "P02", answer)
    assert prepared[2].committer.current() == prepared[4]


def test_case_D12_missing_question_list_not_empty():
    from novel.planning import chapter

    p = proposal([{"近期行动": [{"有序行动": book.plan()["分卷草案"][0]["关键行动"]}]}])
    del p["场次与候选材料编号"][0]["执笔待决项"]
    with pytest.raises(ValueError, match="执笔待决项"):
        chapter.Proposal.model_validate(p)


def test_case_D12_hard_gap_is_returned_never_sent_to_writer(prepared):
    _, (_, svc, _, _), _, _, before, _, _ = prepared
    p = proposal(prepared)
    q = dict(question(), 类别="范围争议", 关联号="R1")
    p["场次与候选材料编号"][0]["执笔待决项"] = [q]
    send(prepared, "P07", p)
    reply = report(p, ("硬缺口",))
    reply["结论"] = "定点改计划"
    reply["处理范围"].update(受影响行动=[1], 最小改处="重新核验交付对象")
    agent = send(prepared, "P02", reply)
    assert agent.status() == "replan" and not agent.schedule()
    with pytest.raises(ValueError):
        agent.adopt()
    row = svc.db.read(lambda c: c.execute("SELECT state,origin FROM chapter_questions").fetchone())
    assert row["state"] == "硬缺口" and '"alias":"R1"' in row["origin"]
    assert agent.gateway.committer.current() == before


def test_case_D12_failed_terminal_issue_rolls_back_adoption(prepared, monkeypatch):
    module, (_, svc, _, clock), gw, _, before, calls, _ = prepared
    p = proposal(prepared)
    send(prepared, "P07", p)
    agent = send(prepared, "P02", report(p))
    service = module.materials.ending

    def crash(c, current, after, position, version, confirmed):
        assert confirmed(c, current, after, version).requirements == (3,)
        raise InterruptedError()

    with monkeypatch.context() as patch:
        patch.setattr(service, "issue", crash)
        with pytest.raises(InterruptedError):
            agent.adopt()
    assert not calls and gw.committer.current() == before
    assert svc.db.read(
        lambda c: [
            r[0]
            for r in c.execute("""SELECT count(*) FROM chapter_plan_adoptions
           UNION ALL SELECT count(*) FROM action_bindings WHERE version=3
           UNION ALL SELECT count(*) FROM tasks WHERE acceptance='P08'""")
        ]
    ) == [0, 0, 0]
    clock.seconds += 120
    result = agent.adopt()
    assert len(calls) == 1 and agent.adopt() == result


def test_case_D12_resolve_local_aliases_and_reread_only_one_anchor(prepared):
    p = proposal(prepared)
    p["必要结果及依据"][0]["前提"] = [[dict(引用="M1", 条件="无")]]
    p["场次与候选材料编号"][0]["新消息"] = [
        dict(来源="A1", 听者=["拟议人物:许川"], 可说范围="许川收到原账册")
    ]
    send(prepared, "P07", p)
    r = report(p)
    r["核对项"][-1]["判定"] = "待查"
    r["结论"] = "待补证"
    r["处理范围"].update(待查事项=[1], 受影响行动=[1])
    first = send(prepared, "P02", r)
    assert first.status() == "read"
    second = send(prepared, "P02", report(p))
    selected = second.candidate()
    assert selected.graph.routes[1][0][0].source == 1 and selected.last == 3
    assert selected.proposal.必要结果及依据[0].前提[0][0].引用 == "M1"
    assert second.adopt().actual.plan == prepared[4].plan + 1


def test_case_D12_changed_source_version_rejects_question(prepared):
    _, (_, svc, _, _), _, _, before, _, _ = prepared
    p = proposal(prepared)
    p["场次与候选材料编号"][0]["执笔待决项"] = [question()]
    send(prepared, "P07", p)
    agent = send(prepared, "P02", report(p, ("可选",)))
    svc.db.write(
        lambda c: (
            c.execute("""UPDATE chapter_questions SET source_version=source_version+1""").rowcount
        )
    )
    with pytest.raises(ValueError, match="changed_question"):
        agent.adopt()
    assert agent.gateway.committer.current() == before


def test_case_D12_restore_rechecks_parent_after_rolling(prepared, monkeypatch):
    # Simulate an old child generated before fixed sites were checked.
    module, (_, svc, _, _), *_ = prepared
    data = proposal(prepared)
    send(prepared, "P07", data)
    plan = send(prepared, "P02", report(data)).adopt().actual
    read = module.ledger.volume.results

    def stale(c, basis):
        parent = read(c, basis)
        before = parent.graph.actions[1]
        alternate = before.预期结果[0].model_copy(update={"场合": "议事厅"})
        parent.graph.actions[1] = before.model_copy(update={"预期结果": [alternate]})
        return parent

    with monkeypatch.context() as m:
        m.setattr(module.ledger.volume, "results", stale)
        with pytest.raises(ValueError, match="changed_occasion"):
            svc.db.read(lambda c: module.results(c, plan))
    assert svc.db.read(lambda c: module.results(c, plan)).chapter == 1
