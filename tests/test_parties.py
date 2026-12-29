"""H12. One P05 card per task, current evidence and a scoped P06 handoff."""

import json
from dataclasses import replace

import pytest

from tests.test_design import case as case
from tests.test_design import cfg as cfg
from tests.test_design import choice, design, direct, issue, record, result
from tests.test_design import source as source

pytestmark = pytest.mark.offline


def test_case_H12_separate_rights_and_interests_then_retract_only_office(case):
    from novel.planning.design import Design
    from novel.planning.parties import Matter, Parties, Proof, Question

    s, replay, brief, _ = case
    first = dict(design(1), 卡号="S03")
    second = dict(design(2, scope="码头"), 卡号="S04")
    replay.frames = issue(first, second) + [
        ("P05", choice()),
        ("P05", choice("码头")),
        ("P06", result()),
    ]
    plan = s.run(11, "受托见证", brief)
    a, b = (n.task for n in plan.nodes)
    role = Matter("代表权", "老方", "船会", "见证")
    goals = tuple(Matter("目标", name, "原件", "交接") for name in ("老方", "船会"))
    records = [
        Proof("M1", "委任", role, 1, end=4),
        *(
            Proof("M1", str(i), g, 1, detail=text)
            for i, (g, text) in enumerate(zip(goals, ("免去误会", "取回凭据"), strict=True))
        ),
    ]
    questions = {
        1: Question("S03", 2, "东", (role,)),
        2: Question("S04", 2, "东", (), topic="交接", parties=("老方", "船会")),
    }

    def job():
        p = Parties(questions, tuple(records))
        return Design(s, 11, "受托见证", brief, read=p.read, trial=p.trial)

    work = job()
    for n in (a, b, plan.merge):
        work.execute(n)
    hand = job().result()
    assert hand.used == (a, b)
    left, right = (json.dumps(w, ensure_ascii=False) for w in replay.calls[2:4])
    assert "代表权" in left and "免去误会" not in left
    assert "免去误会" in right and "取回凭据" in right and "委任" not in right
    records.append(Proof("M1", "撤销", role, 2, status="否决", overrides=("委任",)))
    with pytest.raises(ValueError, match="expired_design"):
        job().result()
    untouched = record(s, b)["result_ref"]
    job().revoke(a, record(s, a)["result_ref"])
    assert job().schedule() == (a,) and record(s, b)["result_ref"] == untouched
    replay.frames = [("P05", choice())]
    job().execute(a)
    assert record(s, a)["state"] == "blocked"
    assert job().schedule() == ()


def test_case_H12_single_success_and_local_rule_are_independent():
    from novel.planning.parties import Matter, Proof, Question, assess

    skill = Matter("能力", "甲", "渡船", "过滩", ("三人", "长篙", "借顺风"))
    local = Matter("认定", "甲", "渡船", "过滩")
    q = Question("S03", 5, "江北", (skill, local))
    past = Proof("M1", "试航", skill, 1, status="单次", sites=("江北",))
    permit = Proof("M2", "当地证", local, 2, sites=("江北",))
    wrong = replace(skill, terms=("五人", "长篙", "借顺风"))
    assert assess(q, (past, permit)).verdicts == ("复试", "适用")
    assert assess(replace(q, needs=(wrong,)), (past,)).verdicts == ("待证",)
    trained = Proof("M1", "掌握", skill, 4)
    south = replace(q, site="江南")
    assert assess(south, (past, permit, trained)).verdicts == ("适用", "待证")
    assert not assess(q, (past, permit)).ready
    assert assess(q, (past, permit, trained)).ready


def test_case_H12_term_consent_and_notice_do_not_follow_title():
    from novel.planning.parties import Matter, Proof, Question, assess

    post = Matter("任职", "沈", "船会", "管事")
    delegation = Matter("代表权", "沈", "船会", "调拨", ("船票", "三张"))
    consent = Matter("同意", "船主", "船会", "调拨", ("船票", "三张"))
    partner = replace(consent, actor="仓主")
    notice = Matter("所知", "沈", "船会", "调拨", ("已收船主信",))
    q = Question("S03", 6, "江南", (post, delegation, consent, partner, notice))
    records = (
        Proof("M1", "授职", post, 5, end=8),
        Proof("M1", "授权前任", replace(delegation, actor="吴"), 1),
        Proof("M2", "到信", replace(notice, actor="吴"), 4),
        Proof("M2", "同意", consent, 2),
        Proof("M3", "拒发", partner, 3, status="否决"),
        Proof("M4", "后批", partner, 7, overrides=("拒发",)),
        Proof("M4", "局部", replace(delegation, terms=("船票", "两张")), 6),
    )
    assert assess(q, records).verdicts == ("适用", "待证", "适用", "冲突", "待证")
    assert assess(replace(q, day=9), records).verdicts == ("待证", "待证", "适用", "适用", "待证")
    assert "后批" not in {p.event for p in assess(q, records).records}


def test_case_H12_rule_proposal_checks_old_limits_without_reopening_them():
    from novel.planning.parties import Matter, Proof, Question, assess

    license = Matter("规则", "官船", "城门", "通行")
    ban = Proof("M1", "旧例", license, 1, status="否决", sites=("南门",), end=4)
    failure = Proof("M2", "被阻", license, 3, status="受阻", sites=("南门",), end=3)
    proposal = Proof("M3", "拟案", license, 2, sites=("南门",))
    q = Question("S03", 8, "南门", (), proposal=proposal)
    assert assess(q, (ban, failure)).conflicts == ("旧例", "被阻")
    assert not assess(q, (ban, failure)).ready
    next_day = replace(q, proposal=replace(proposal, since=5))
    assert assess(next_day, (ban, failure)).ready
    elsewhere = replace(q, proposal=replace(proposal, sites=("北门",)))
    assert assess(elsewhere, (ban, failure)).ready
    assert not assess(replace(next_day, needs=(license,)), (ban, failure)).ready
    current = replace(ban, end=None)
    allowed = replace(proposal, event="批文")
    active = Question("S03", 8, "南门", (license,))
    assert assess(active, (current, allowed)).verdicts == ("待证",)
    assert assess(active, (current, replace(allowed, overrides=("旧例",)))).ready


def test_case_H12_first_contact_only_and_deadlines_without_forced_side_actions():
    from novel.planning.bounds import Interval
    from novel.planning.parties import Pending, first_contacts

    entries = (
        Pending("A", "甲", Interval(1, 8), resources=("仓1",)),
        Pending("B", "甲", Interval(4, 7), sites=("南门",)),
        Pending("C", "乙", Interval(1, 9), messages=("收信人乙·信2",)),
        Pending("D", "乙", Interval(2, 8), messages=("收信人丙·信2",)),
        Pending("E", "丙", Interval(1, 5)),
        Pending("F", "丁", Interval(1, 9), results=("卸货",)),
        Pending("G", "戊", Interval(8, 9), resources=("仓1",)),
    )
    got = first_contacts(
        entries,
        Interval(3, 6),
        resources=("仓1",),
        sites=("南门",),
        messages=("收信人丙·信2",),
        results=("卸货",),
    )
    assert got == ((3, "A"), (3, "D"), (3, "F"), (5, "E"))
    assert first_contacts(entries, Interval(1, 2)) == ()


def test_case_H12_p05_cannot_use_unavailable_or_unbound_terms(case):
    from novel.planning.design import Design
    from novel.planning.parties import Matter, Parties, Proof, Question

    s, replay, brief, _ = case
    replay.frames = direct(dict(design(1), 卡号="S03")) + [("P05", choice())]
    node = s.run(11, "消息", brief).nodes[0]
    m = Matter("所知", "甲", "船会", "新制")
    p = Parties({1: Question("S03", 3, "东", (m,))}, (Proof("M2", "前情", m, 1),))
    with pytest.raises(ValueError, match="missing_basis"):
        Design(s, 11, "消息", brief, read=p.read, trial=p.trial).execute(node.task)
    assert len(replay.calls) == 2


def test_case_H12_old_citation_cannot_prove_restored_right_or_assume_stable_skill():
    from novel.planning.parties import Matter, Proof, Question, assess

    m = Matter("代表权", "许", "船会", "报账")
    q = Question("S03", 4, "江北", (m,))
    auth = Proof("M1", "委任", m, 1)
    stop = Proof("M2", "离任", m, 2, status="否决", overrides=("委任",))
    new = Proof("M3", "复职", m, 3, overrides=("离任",))
    assert not assess(q, (auth, stop, new), cited={"M1"}).ready
    assert assess(q, (auth, stop, new), cited={"M3"}).ready
    effect = Matter("能力", "许", "旧账", "辨真", ("侧光",))
    once = Proof("M4", "初验", effect, 2, status="单次", sites=("江北",))
    retry = replace(q, needs=(replace(effect, kind="复试"),))
    assert assess(retry, (once,)).ready
    assert not assess(replace(retry, site="江南"), (once,)).ready
    assert not assess(replace(retry, needs=(effect,)), (once,)).ready
