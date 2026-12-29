"""N03. Reconstruct one V06 reading boundary from a selected draft or a locked frame."""

from dataclasses import replace

import pytest

from novel.verify.semantic.model import Concern
from tests import test_review_flow as audit
from tests.test_candidate_extract import quote
from tests.test_preflight_grouped import approved as approved
from tests.test_preflight_grouped import base as base
from tests.test_preflight_grouped import closing as closing
from tests.test_preflight_grouped import comparison_for as comparison_for
from tests.test_preflight_grouped import end as end
from tests.test_preflight_grouped import fixture as fixture
from tests.test_preflight_grouped import grouped_gate as grouped_gate
from tests.test_preflight_grouped import grouped_passed as grouped_passed
from tests.test_preflight_grouped import library as library
from tests.test_preflight_grouped import opened as opened
from tests.test_preflight_grouped import ready as ready
from tests.test_preflight_grouped import released as released
from tests.test_preflight_grouped import source as source
from tests.test_preflight_grouped import two as two
from tests.test_release import PASS, TASK, send
from tests.test_release import assigned as assigned
from tests.test_release import planned as planned

pytestmark = pytest.mark.offline
ASK = Concern("关系", "沈禾对许川的称呼是否随场合改变？", "沈禾", "重要关系", "待辨", 1)
HEAR = Concern("知情", "沈禾当时看清是谁收了原账册吗？", "沈禾", "披露资格", "感知", 1)
LINES = (
    "沈禾推开门。",
    "沈禾在堂上称许川为许大人。",
    "关上门，沈禾依然叫他许兄。",
    "沈禾又问许川是否同行。",
)


def test_case_N03_public_and_private_names_belong_to_the_same_candidate(assigned):
    from novel.verify import extract
    from novel.verify.semantic.evidence import prepare

    _, (_, svc, store, _), s, plan = assigned
    send(assigned, "P08", TASK)
    send(assigned, "W01", PASS)
    audit.pickup.draft.write(assigned, "\n".join(LINES))
    answer = audit.pickup.answer(coverage=range(1, 5))
    answer["待辨"] = [
        dict(所疑="两种称呼是否表示反目", 可能所指=["许川"], 引句=[quote(LINES[1], 2)])
    ]
    answer["未完"] = [
        dict(
            事项="是否同行", 在场者=["沈禾", "许川"], 已到哪一步="只问了", 引句=[quote(LINES[3], 4)]
        )
    ]
    audit.pickup.send(extract, assigned, 1, answer)
    agg = audit.pickup.agent(extract, assigned).result()

    def get(concern=ASK, **options):
        return svc.db.read(lambda c: prepare(c, store, s, concern, parent=plan.task, **options))

    case = get()
    assert case.branch == agg.candidate.branch and case.writer == agg.candidate.writer
    assert case.anchor == agg.doubts[0].source
    assert tuple(q.quote for q in case.initial) == LINES[:3] and case.reserve[0].quote == LINES[3]
    assert "反目" not in case.previous
    assert case == get(viewpoint=case.viewpoint, moment=case.moment, cutoff=case.cutoff)
    assert not get(replace(ASK, impact="普通细节"))
    short = get(cutoff=(1, 2, len(LINES[1])))
    assert short.key != case.key and not short.reserve and len(short.initial) == 2
    for options in (
        dict(moment=case.moment + 1),
        dict(viewpoint="许川"),
        dict(cutoff=(1, 2, 1)),
        dict(cutoff=(1, 4, 1000)),
    ):
        with pytest.raises(ValueError):
            get(**options)
    for wrong in (replace(ASK, index=2), replace(ASK, person="船夫"), replace(ASK, cause="补查")):
        with pytest.raises(ValueError):
            get(wrong)
    pending = Concern("未完事项", "沈禾的邀约得到回应了吗？", "沈禾", "行动", "未完", 1)
    last = get(pending)
    assert last.anchor == agg.unfinished[0].source
    assert tuple(q.quote for q in last.initial) == LINES[1:]
    assert "已答应" not in last.previous
    with pytest.raises(ValueError):
        get(replace(pending, person="柳姨"))


def test_case_N03_second_scene_does_not_inherit_the_first_speakers_words(two):
    from novel.verify.semantic.evidence import prepare
    from tests.test_coverage_review import merged
    from tests.test_scene_chain import one, run

    _, (_, svc, store, _), s, plan = two
    opts = dict(moments=(1, 2))
    one(two, 1, **opts)
    one(two, 2, **opts)
    agg = merged(run(two, **opts))
    q = replace(HEAR, index=4, question="沈禾在桥头问的是哪件事？")
    case = svc.db.read(lambda c: prepare(c, store, s, q, parent=plan.task))
    assert case.anchor == agg.changes[3].source
    assert case.viewpoint == "沈禾" and case.moment == 2
    assert all("今夜不走" not in v.quote for v in (*case.initial, *case.reserve))
    assert "今夜不走" not in case.previous
    assert "今夜开船吗" in case.initial[0].quote
    with pytest.raises(ValueError):
        svc.db.read(lambda c: prepare(c, store, s, HEAR, parent=plan.task, cutoff=case.cutoff))


def test_case_N03_locked_witness_is_not_the_later_listeners(grouped_gate):
    from novel.commit.publish import Publisher
    from novel.verify.semantic.evidence import prepare

    gate = grouped_gate
    snap = Publisher(gate).submit(gate.prepare("知情资格").request).actual

    def get(q=HEAR, **options):
        return gate.db.read(lambda c: prepare(c, gate.store, snap, q, **options))

    case = get()
    assert not case.writer and case.branch is None and case.viewpoint == "沈禾" and case.moment == 1
    assert "接过原账册" in case.anchor.quote
    assert all("今夜" not in q.quote for q in (*case.initial, *case.reserve))
    assert case == get(viewpoint=case.viewpoint, moment=case.moment, cutoff=case.cutoff)
    assert get(moment=2).key != case.key
    assert get(cutoff=(1, 1, case.anchor.spans[-1].end)).key != case.key
    for options in (dict(moment=0), dict(viewpoint="船夫"), dict(cutoff=(1, 1, 2))):
        with pytest.raises(ValueError):
            get(**options)
    with pytest.raises(ValueError):
        get(replace(HEAR, index=3))


def test_case_N03_only_the_selected_v02_lookup_can_open_that_turn(assigned):
    from novel.verify.semantic.evidence import prepare

    _, (_, svc, store, _), s, plan = assigned
    send(assigned, "P08", TASK)
    send(assigned, "W01", PASS)
    agg = audit.setup_review(assigned, audit.DONE)
    audit.send(assigned, 1, "independent")

    def lookup(data):
        row = data["逐项裁定"][0]
        row.pop("阅读疑点")
        row.update(判定="补查证据", 待查处=[dict(对象="沈禾", 缺哪一步="是否亲见签收")])

    audit.send(assigned, 2, "compare", adapt=lookup)
    assert audit.audit(assigned).result().status == "evidence"
    q = replace(HEAR, cause="补查")
    case = svc.db.read(lambda c: prepare(c, store, s, q, parent=plan.task))
    assert case.anchor == agg.changes[0].source
    with pytest.raises(ValueError):
        svc.db.read(lambda c: prepare(c, store, s, replace(q, index=2), parent=plan.task))

    from tests.test_semantic_flow import investigation, turn

    def quote(text):
        return dict(材料编号="M1", 段号=1, 引句=text)

    value = dict(
        问题=case.concern.question,
        所查范围=["M1"],
        前引=[quote("许川从沈禾手里")],
        后引=[quote("接过原账册")],
        可证结论="写明许川当面接收，未另述沈禾的视线。",
        仍未定=["沈禾是否亲眼看清"],
        建议="补记",
        适用的人=q.person,
        时点=case.moment,
        层次="当面交接",
    )
    before = audit.audit(assigned).result()
    with pytest.raises(ValueError, match="missing_new_evidence"):
        audit.audit(assigned).supplement()
    assert audit.audit(assigned).result() == before
    turn(assigned, case, "V06", value)
    finding = investigation(assigned, case).result()
    assert audit.audit(assigned).supplement() == (3,)
    audit.send(assigned, 3, "compare")
    result = audit.audit(assigned).result()
    assert result.passed and result.receipt != before.receipt
    assert audit.audit(assigned).supplement() == ()
    assert svc.db.read(
        lambda c: tuple(
            row[0]
            for row in c.execute(
                "SELECT receipt_id FROM receipts WHERE operation='candidate_review' ORDER BY receipt_id"
            )
        )
    ) == (before.receipt, result.receipt)
    assert investigation(assigned, case).result() == finding
    assert svc.db.read(lambda c: prepare(c, store, s, q, parent=plan.task)) == case
