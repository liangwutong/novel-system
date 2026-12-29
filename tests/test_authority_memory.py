"""N05. Prove authority from the occurrences already approved in a locked chapter."""

import pytest

from novel.commit.publish.entities import roles
from novel.memory import transfer
from novel.memory.replay.projection import Event, Party, derive
from tests.test_candidate_extract import statement
from tests.test_preflight_grouped import approved as approved
from tests.test_preflight_grouped import grouped_gate as grouped_gate
from tests.test_preflight_grouped import grouped_passed as grouped_passed
from tests.test_preflight_grouped import two as two
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_transfer import action, page

pytestmark = pytest.mark.offline

NAMES = {"船会": 1, "沈禾": 2, "许川": 3, "卫章": 4}


def rule(
    who="船会",
    effect="允许转授",
    *,
    site="南港",
    exception="无",
    override="无",
    cost="无",
    condition="无",
):
    line = f"{site}的港令对{who}{effect}处置货船，条件{condition}，例外{exception}，代价{cost}，{override}。"
    return dict(
        statement("规则", line),
        主体=who,
        对象="货船",
        前态="无",
        后态="生效",
        感知者=[],
        附项=dict(
            地点=site,
            适用方=who,
            行为="处置",
            条件=condition,
            效果=effect,
            代价=cost,
            例外=exception,
            起止="永久",
            覆盖关系=override,
        ),
    )


def grant(
    giver="船会",
    holder="沈禾",
    *,
    site="南港",
    term="第1日至第8日",
    condition="无",
    delegation="可转授",
    state="已授权",
):
    line = f"{giver}向{holder}{state}，{term}在{site}处置货船，条件{condition}，{delegation}。"
    return dict(
        statement("权限", line),
        主体=holder,
        对象="货船",
        前态="无",
        后态=state,
        感知者=[],
        附项=dict(
            授予方=giver, 事项="处置", 范围=site, 起止=term, 条件=condition, 转授限制=delegation
        ),
    )


def post(state="在任", day=1):
    line = f"船会任沈禾为代行掌柜，自第1日至第3日，{state}。"
    return dict(
        statement("任职", line),
        时点=f"第{day}日",
        主体="沈禾",
        对象="掌柜",
        前态="无",
        后态=state,
        感知者=[],
        附项=dict(职位="掌柜", 组织="船会", 授予方="船会", 性质="代行", 任期="第1日至第3日"),
    )


def exercise(day=2, result="已完成"):
    a = action(f"许川在南港处置货船，{result}。", "许川", "货船", "处置", result, result)
    a["时点"] = f"第{day}日"
    a["附项"]["地点"] = "南港"
    return a


def histories(tmp_path, *rows):
    book = page(tmp_path, transfer, rows, branch=None)
    events = []
    for i, row in enumerate(book.changes, 1):
        participants = tuple(
            Party(role, name, NAMES.get(name), text, path, stance)
            for role, name, text, path, stance in roles(row.item)
        )
        events.append(Event(i, 1, 2, 1, row, participants))
    assert len(events) == len(rows)
    return derive(transfer.Basis("舟", {}, (), (), ()), events)


def query(who=3, site="南港", target="货船", action="处置"):
    from novel.memory.authority import Need

    return Need(who, target, action, site)


def test_case_N05_read_exact_locked_control_not_disposal_after_restart(grouped_gate):
    from novel.commit.publish import Publisher
    from novel.memory.authority import read

    gate = grouped_gate
    req = gate.prepare("分场权限").request
    snap = Publisher(gate).submit(req).actual

    def check(c):
        book = read(c, gate.store, snap, day=1)
        assert book.controls.amount("实体2", "持有", "实体3") == 1
        assert not book.decide(query(target="原账册")).allowed
        assert not book.grants and not book.offices and not book.rules
        cut = read(c, gate.store, snap, day=1, cutoff=(1, 1, 2))
        assert not cut.controls.amount("实体2", "持有", "实体3")

    gate.db.read(check)
    gate.db.read(check)


def test_case_N05_office_and_independent_grant_have_different_endings(tmp_path):
    from novel.memory.authority import Authority

    linked = grant(condition="任船会掌柜期间")
    p = histories(tmp_path, rule(), post(), linked, grant("沈禾", "许川"))
    assert Authority(p, 2).decide(query()).allowed
    assert not Authority(p, 4).decide(query()).allowed
    p = histories(tmp_path / "resigned", rule(), post(), linked, post("已离任", 2))
    assert not Authority(p, 2).decide(query(2)).allowed
    p = histories(tmp_path / "separate", rule(), post(), linked, grant(), post("已离任", 2))
    assert Authority(p, 3).decide(query(2)).allowed
    assert not Authority(p, 9).decide(query(2)).allowed


@pytest.mark.parametrize(
    "rows",
    [
        (post(),),
        (grant(),),
        (rule(), grant(delegation="待证"), grant("沈禾", "许川")),
        (rule(), grant(delegation="不得转授"), grant("沈禾", "许川")),
        (grant("许川", "沈禾"), grant("沈禾", "许川")),
        (rule(), grant(), grant("沈禾", "许川", condition="持有通行证")),
        (rule(), grant(), grant("沈禾", "许川", term="第4日至第9日")),
        (rule(), grant(), grant("沈禾", "许川"), grant(state="已撤销")),
        (rule(), grant(), grant("沈禾", "许川"), rule("许川", "禁止"), rule("许川", "允许")),
        (rule(), grant(), grant("沈禾", "许川"), rule("许川", "禁止", exception="未说明")),
        (rule("许川", "允许", cost="交纳三钱"),),
    ],
)
def test_case_N05_unproved_authority_or_conflict_does_not_pass(tmp_path, rows):
    from novel.memory.authority import Authority

    result = Authority(histories(tmp_path, *rows), 2).decide(query())
    assert not result.allowed and result.reason


def test_case_N05_intersection_and_exception_are_local_to_the_evidence(tmp_path):
    from novel.memory.authority import Authority

    p = histories(
        tmp_path,
        rule(),
        grant(),
        grant("沈禾", "许川", site="南港、北港"),
        rule("许川", "禁止", exception="许川"),
    )
    a = Authority(p, 3)
    yes = a.decide(query())
    assert yes.allowed and set(yes.events) == {1, 2, 3, 4}
    assert not a.decide(query(site="北港")).allowed
    assert not a.decide(query(action="拆毁")).allowed
    assert not a.decide(query(target="货舱")).allowed
    assert not a.decide(query(4)).allowed


def test_case_N05_explicit_override_and_crossport_recognition(tmp_path):
    from novel.memory.authority import Authority

    p = histories(
        tmp_path,
        rule("许川", "禁止"),
        rule("许川", "允许", override="覆盖南港的港令对许川禁止处置货船"),
        rule("许川", "承认南港", site="北港"),
    )
    a = Authority(p, 3)
    assert a.decide(query()).allowed
    assert a.decide(query(site="北港")).allowed
    assert not a.decide(query(site="东港")).allowed


def test_case_N05_one_charge_per_actual_event_even_after_restart(tmp_path):
    from novel.memory.authority import Authority

    p = histories(
        tmp_path,
        rule(),
        grant(condition="限2次"),
        grant("沈禾", "许川", condition="限1次"),
        exercise(result="准备"),
        exercise(),
        exercise(4),
    )
    p.events.append(p.events[-2])
    assert Authority(p, 1).decide(query()).allowed
    for a in (Authority(p, 2), Authority(p, 4)):
        assert a.used == {2: {5}, 3: {5}}
        assert not a.decide(query()).allowed
        assert a.decide(query(2)).remaining == 1


def test_case_N05_planning_needs_the_whole_cited_chain(tmp_path):
    from novel.memory.authority import Authority
    from novel.planning.parties import assess

    p = histories(tmp_path, rule(), grant(), grant("沈禾", "许川"))
    a = Authority(p, 2)
    visible = {f"Z{i}": e.row.source for i, e in enumerate(p.events, 1)}
    q, proofs = a.planning(query(), visible)
    assert assess(q, proofs).ready
    assert not assess(q, proofs, cited={"Z1", "Z3"}).ready
    del visible["Z2"]
    q, proofs = a.planning(query(), visible)
    assert not assess(q, proofs).ready


def test_case_N05_new_rule_needs_replanning_before_applying_it(assigned):
    from novel.memory.authority import review
    from novel.verify.review import checklist
    from tests.test_release import PASS, TASK, send
    from tests.test_review_flow import setup_review

    send(assigned, "P08", TASK)
    send(assigned, "W01", PASS)
    _, (_, svc, store, _), snap, plan = assigned
    proposal = rule("沈禾", "允许")
    proposal.update(
        对象="原账册",
        引句=[{"材料别号": "本稿", "段号": 1, "引句": "南港的新令允许沈禾处置原账册。"}],
    )
    agg = setup_review(assigned, proposal["引句"][0]["引句"], [proposal])

    def check(c):
        view = transfer.trial(c, store, snap, plan, agg)
        assert review(c, store, snap, plan, agg, view) == ((1, 1),)
        assert view.unresolved == [((1, 1, 1), transfer.UNPROVED_PERMISSION)]
        records = {r.id: r for r in plan.graph.memory.records}
        issues, *_ = checklist.agenda(
            agg, plan, view, records, {n: f"M{n}" for n in records}, None, (), "核验"
        )
        assert any(x.missing and x.changes == (1,) for x in issues)

    svc.db.read(check)


def test_case_N05_same_day_later_parent_cannot_validate_past_delegation(tmp_path):
    from novel.memory.authority import Authority

    p = histories(tmp_path, grant(), rule())
    assert not Authority(p, 3).decide(query(2)).allowed


def test_case_N05_actual_control_is_not_a_permit_and_quoted_claims_are_not_rules(tmp_path):
    from novel.memory.authority import Authority

    observed = dict(
        statement("关系", "许川实际控制货船。"),
        主体="许川",
        对象="货船",
        感知者=[],
        前态="无",
        后态="实际控制",
        附项=dict(方向="单方", 场合="南港", 表现="实际控制"),
    )
    rumor = dict(
        statement("言语", "许川声称自己有权处置货船。"),
        主体="许川",
        对象="货船",
        感知者=[],
        前态="无",
        后态="已说",
        附项=dict(听者=[], 命题="有权处置货船", 来源="自称"),
    )
    a = Authority(histories(tmp_path, observed, rumor), 2)
    assert a.control[3, "货船"].event == 1
    assert not a.rules and not a.decide(query()).allowed


def test_case_N05_exact_adoption_and_source_required_even_for_approved_story_rule(
    request, monkeypatch
):
    from novel.memory.authority import review
    from tests import test_planning_chapter as drafting
    from tests.test_release import PASS, TASK, send
    from tests.test_review_flow import setup_review

    line = "第1日南港的新令生效，允许沈禾处置原账册。"
    original = drafting.proposal

    def proposal(prepared):
        p = original(prepared)
        p["必要结果及依据"][0]["行动"]["描述"] += line
        return p

    monkeypatch.setattr(drafting, "proposal", proposal)
    given = request.getfixturevalue("assigned")
    send(given, "P08", TASK)
    send(given, "W01", PASS)
    _, (_, svc, store, _), snap, plan = given
    change = rule("沈禾", "允许")
    change.update(对象="原账册", 时点="第1日", 引句=[{"材料别号": "本稿", "段号": 1, "引句": line}])
    agg = setup_review(given, line, [change])

    def check(c):
        view = transfer.trial(c, store, snap, plan, agg)
        assert review(c, store, snap, plan, agg, view) == ()
        assert not view.unresolved
        c.execute(
            "UPDATE chapter_plan_adoptions SET comparison=json_set(comparison,'$.checked',json('[]')) WHERE book_id=?",
            (snap.book_id,),
        )
        assert review(c, store, snap, plan, agg, view) == ((1, 1),)

    svc.db.write(check)


def test_case_N05_only_confirmed_grantor_and_unambiguous_delegation(tmp_path):
    from dataclasses import replace

    from novel.memory.authority import Authority

    p = histories(
        tmp_path, rule(), grant(condition="限1次"), grant("沈禾", "许川", delegation="待证")
    )
    a = Authority(p, 2)
    assert a.can_grant("沈禾", "处置", "货船", "南港")
    assert not a.can_grant("沈禾", "处置", "货船", "南港、外港")
    assert a.can_use("许川", "处置", "货船", "南港")
    assert not a.can_grant("许川", "处置", "货船", "南港")
    last = p.events[-1]
    p.events[-1] = replace(
        last,
        parties=tuple(replace(r, entity=None) if r.role == "授予方" else r for r in last.parties),
    )
    assert not Authority(p, 2).decide(query()).allowed


def test_case_N05_unclear_rule_cannot_lift_a_restriction(tmp_path):
    from novel.memory.authority import Authority

    p = histories(tmp_path, rule(), grant(), grant("沈禾", "许川"), rule("许川", "待证"))
    assert not Authority(p, 3).decide(query()).allowed
