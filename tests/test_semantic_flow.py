"""Real staged candidate and gateway calls, without live model traffic."""

import pytest

from novel.core.rights import Receiver
from novel.verify import extract
from tests import test_candidate_extract as pickup
from tests import test_review_flow as flow
from tests.test_review_flow import approved as approved
from tests.test_review_flow import assigned as assigned
from tests.test_review_flow import base as base
from tests.test_review_flow import comparison_for as comparison_for
from tests.test_review_flow import end as end
from tests.test_review_flow import fixture as fixture
from tests.test_review_flow import opened as opened
from tests.test_review_flow import planned as planned
from tests.test_review_flow import ready as ready
from tests.test_review_flow import released as released
from tests.test_review_flow import source as source

pytestmark = pytest.mark.offline
WHO = Receiver("V06", "deepseek", "cn", 0, False, False)
LINES = (
    "私下沈禾仍叫他许川。",
    "沈禾在堂上称许川为许大人。",
    "旁人没有听清。",
    "回去后沈禾又叫他许川。",
)


def stage(approved):
    from novel.verify import semantic as s

    pickup.draft.write(approved, "\n".join(LINES))
    doubt = dict(
        所疑="沈禾此时称许川为许大人的场合", 可能所指=["许川"], 引句=[pickup.quote(LINES[1], 2)]
    )
    pickup.send(extract, approved, 1, dict(pickup.answer(coverage=(1, 2, 3, 4)), 待辨=[doubt]))
    pickup.agent(extract, approved).result()
    _, (_, svc, store, _), snap, plan = approved
    concern = s.Concern("关系", "沈禾对许川的称呼是否随场合改变？", "沈禾", "重要关系", "待辨", 1)
    return svc.db.read(lambda c: s.prepare(c, store, snap, concern, parent=plan.task))


def investigation(approved, case, client=None):
    from novel.verify.semantic import Investigation

    return Investigation(client or pickup.prepare(approved).gateway, approved[1][2], WHO, case)


def turn(approved, case, mode, reply):
    run = investigation(approved, case)
    assert run.schedule() == run.schedule() == mode
    job = run.job()
    packet = run.gateway.prepare(job)
    assert job.request.branch == case.branch and job.purpose == "review"
    replay, client = pickup.transport(approved[1], job.step, packet.frozen, reply)
    investigation(approved, case, client).execute()
    replay.finish()
    return packet.compiled.user


def answer(case, *, wait=False, m=3):
    def q(i):
        return dict(材料编号=f"M{i}", 段号=i, 引句=LINES[i - 1])

    return dict(
        问题=case.concern.question,
        所查范围=[f"M{i}" for i in range(1, m + 1)],
        前引=[q(2) if wait else q(1)],
        后引=[] if wait else [q(2 if m == 3 else m)],
        可证结论="待证" if wait else "堂上敬称与私下直呼并存",
        仍未定=["许川私下的称呼是否沿用"] if wait else [],
        建议="待查" if wait else "沿用",
        适用的人="沈禾",
        时点=case.moment,
        层次="亲历",
    )


def test_case_N03_one_decision_joins_compare_but_not_independent(approved):
    case = stage(approved)
    first = turn(approved, case, "V06", answer(case))
    assert "敬称与私下直呼并存" not in first and LINES[3] not in first
    run = investigation(approved, case)
    assert run.schedule() == "V02"
    result = run.result()
    assert result.answer.建议 == "沿用" and len(result.quotes) == 2
    assert investigation(approved, case).result() == result
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    assert "敬称与私下直呼并存" not in audit.gateway.prepare(audit.job(1)).compiled.user
    flow.send(approved, 1, "independent")
    assert audit.schedule() == (2,)
    assert "敬称与私下直呼并存" in audit.gateway.prepare(audit.job(2)).compiled.user
    assert sum(x.kind == "语义复核" for x in audit.packet(2).issues) == 1
    flow.send(approved, 2, "compare")
    assert audit.result().receipt
    assert run.schedule() == "V02"


def test_case_N03_separate_b03_then_reopen_only_new_granted_text(approved):
    case = stage(approved)
    turn(approved, case, "V06", answer(case, wait=True))
    request = dict(
        决定="回读原段",
        条目=[
            dict(
                材料编号="M3",
                起段偏移=0,
                止段偏移=1,
                疑点="许川私下的称呼是否沿用",
                用途="核对私下场合",
            )
        ],
    )
    body = turn(approved, case, "B03", request)
    assert LINES[3] not in body
    response = answer(case, m=4)
    response["前引"] = [dict(材料编号="M2", 段号=2, 引句=LINES[1])]
    again = turn(approved, case, "review", response)
    assert LINES[3] in again and "首轮记录" in again
    assert investigation(approved, case).result().answer.建议 == "沿用"


def test_case_N03_no_repeat_on_gap_no_new_material(approved):
    case = stage(approved)
    turn(approved, case, "V06", answer(case, wait=True))
    turn(approved, case, "B03", dict(决定="继续"))
    run = investigation(approved, case)
    assert run.schedule() == "V02" and run.result().answer.建议 == "待查"
    assert flow.audit(approved).schedule() == (1,)
    flow.send(approved, 1, "independent")
    audit = flow.audit(approved)
    assert audit.schedule() == (2,)
    assert any(i.kind == "语义复核" and i.missing for i in audit.packet(2).issues)


def test_case_N03_hard_gap_only_does_one_extra_read_and_rechecks_with_same_authority(approved):

    from novel.verify.review.protocol import Comparison
    from novel.verify.semantic.handoff import concerns, investigate
    from tests.integration.learning.replay import Script

    _, (cfg, svc, store, _), s, plan = approved
    flow.setup_review(approved, flow.DONE)
    flow.send(approved, 1, "independent")

    def ask(data):
        row = data["逐项裁定"][0]
        row.pop("阅读疑点")
        row.update(
            判定="补查证据", 待查处=[dict(对象="沈禾", 缺哪一步="知情｜是否当面收到原账册？")]
        )

    preview = flow.audit(approved, semantic=WHO)
    assert preview.schedule() == (2,)
    assert "知情｜问题" in preview.gateway.prepare(preview.job(2)).compiled.user
    original = flow.send(approved, 2, "compare", adapt=ask, semantic=WHO)
    audit = flow.audit(approved)
    assert audit.result().status == "evidence"
    issues = concerns(audit.result().verdict)
    assert len(issues) == 1 and issues[0].kind == "知情"
    original["逐项裁定"][0]["待查处"][0]["缺哪一步"] = "回读普通细节"
    assert not concerns(Comparison.model_validate(original))
    original["逐项裁定"][0]["待查处"][0]["缺哪一步"] = "知情｜听见了吗？听到多少？"
    with pytest.raises(ValueError, match="invalid_semantic_question"):
        concerns(Comparison.model_validate(original))
    script = Script(cfg, svc)
    worker = flow.audit(approved, script.gateway(), semantic=WHO)

    def line(text):
        return dict(材料编号="M1", 段号=1, 引句=text)

    script.expect(
        "V06",
        "main",
        dict(
            问题=issues[0].question,
            所查范围=["M1"],
            前引=[line("许川从沈禾手里")],
            后引=[line("接过原账册")],
            可证结论="许川从沈禾处当面接收。",
            仍未定=[],
            建议="补记",
            适用的人="沈禾",
            时点=0,
            层次="当事人",
        ),
        "是否当面收到原账册",
    )
    assert investigate(worker, WHO) == (3,)
    assert len(script.calls) == 1 and not script.queue
    flow.send(approved, 3, "compare", semantic=WHO)
    assert audit.result().passed
    assert not investigate(worker, WHO) and len(script.calls) == 1


def test_case_N03_changed_branch_and_unfinished_question_do_not_clear_review(approved):
    from dataclasses import replace

    import pytest

    case = stage(approved)
    with pytest.raises(ValueError):
        investigation(approved, replace(case, branch="他支")).schedule()
    run = investigation(approved, case)
    assert run.schedule() == "V06"
    with pytest.raises(ValueError, match="pending_semantic_review"):
        flow.audit(approved).schedule()
    assert run.schedule() == "V06"
    turn(approved, case, "V06", answer(case, wait=True))
    assert run.schedule() == "B03"


def test_case_N03_same_words_in_separate_review_items_need_separate_receipts(approved):
    from dataclasses import replace

    from novel.verify.semantic import prepare
    from novel.verify.semantic.handoff import concerns

    _, (_, svc, store, _), snap, plan = approved
    flow.setup_review(approved, flow.DONE)
    flow.send(approved, 1, "independent")

    def ask(data):
        for row in data["逐项裁定"][:2]:
            row.pop("阅读疑点")
            row.update(
                判定="补查证据", 待查处=[dict(对象="沈禾", 缺哪一步="知情｜是否当面收到原账册？")]
            )

    flow.send(approved, 2, "compare", adapt=ask)
    audit = flow.audit(approved)
    gaps = concerns(audit.result().verdict)
    assert [g.index for g in gaps] == [1, 2]

    def read(gap):
        return svc.db.read(lambda c: prepare(c, store, snap, gap, parent=plan.task))

    with pytest.raises(ValueError, match="wrong_semantic_trigger"):
        read(replace(gaps[0], question="是否决裂？", kind="关系"))
    case = read(gaps[0])

    def q(text):
        return dict(材料编号="M1", 段号=1, 引句=text)

    turn(
        approved,
        case,
        "V06",
        dict(
            问题=gaps[0].question,
            所查范围=["M1"],
            前引=[q("许川从沈禾手里")],
            后引=[q("接过原账册")],
            可证结论="当面接收",
            仍未定=[],
            建议="补记",
            适用的人="沈禾",
            时点=0,
            层次="交付",
        ),
    )
    with pytest.raises(ValueError, match="missing_new_evidence"):
        audit.supplement()
    assert audit.result().status == "evidence"
