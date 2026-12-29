"""D06. Admission, publication and planning are different receipts."""

from dataclasses import replace

import pytest

from novel.core.runtime import Phase
from novel.workflow import graph
from tests import test_commission_extract as first
from tests import test_commission_intent as fourth
from tests import test_commission_resolve as second
from tests import test_commission_verify as third
from tests.test_commission_intent import api as api
from tests.test_commission_intent import ready as ready
from tests.test_commission_intent import source as source

pytestmark = pytest.mark.offline


@pytest.fixture
def prepared(api, ready):
    fourth.send(api, ready, "main", fourth.main())
    return ready


def test_case_D06_opening_requires_verified_intent(ready):
    from novel.memory.opening import Opening

    case, gw = ready
    with pytest.raises(ValueError, match="incomplete_intent"):
        Opening(case[1], case[2]).publish()
    assert gw.committer.current().memory == 0
    assert case[1].db.read(lambda c: graph.current(c, case[1].book, 1)["state"]) == "ready"


def test_case_D06_publication_is_single_atomic_receipt_and_traces_sources(prepared):
    from novel.memory.opening import Opening, evidence, planning

    (cfg, svc, store, clock), gw = prepared
    service = Opening(svc, store)
    before = gw.committer.current()

    def stop(event):
        if event.phase == Phase.AFTER_WRITE:
            raise InterruptedError

    clock.pause = stop
    with pytest.raises(InterruptedError):
        service.publish()
    assert gw.committer.current() == before
    for table in ("memory_publications", "memory_records", "memory_evidence"):
        assert (
            svc.db.read(
                lambda c, table=table: c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            )
            == 0
        )
    clock.seconds = 100
    clock.pause = lambda event: None
    receipt = Opening(svc, store).publish()
    assert receipt.operation == "opening"
    assert receipt.actual == replace(before, snapshot_id="opening1", memory=1)
    assert service.publish() == receipt
    plan = svc.db.read(lambda c: planning(c, receipt.actual))
    assert (
        len(plan.records) == 3
        and len(plan.intent.items) == 3
        and plan.receipt == receipt.receipt_id
    )
    assert "柳荫" in repr(plan.intent.items)
    assert plan.intent_records == {1: (1,), 2: (2,), 3: ()}
    for n, quote in ((1, fourth.PUBLIC), (2, fourth.SECRET), (3, fourth.END)):
        record = dict(receipt.mapping)[n]
        (source,) = svc.db.read(lambda c, record=record: evidence(c, store, receipt.actual, record))
        assert source.quote == quote and source.source.owner_id == svc.book
    (successor,) = receipt.successors
    assert svc.db.read(lambda c: graph.current(c, svc.book, 1)["sealed"]) == 1
    assert svc.db.read(lambda c: graph.current(c, svc.book, successor)["state"]) == "ready"
    assert (
        svc.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM receipts WHERE operation='opening'"
            ).fetchone()[0]
        )
        == 1
    )
    for wrong in (
        before,
        replace(receipt.actual, book_id="other"),
        replace(receipt.actual, memory=5),
    ):
        with pytest.raises(ValueError):
            svc.db.read(lambda c, wrong=wrong: planning(c, wrong))


def commission(request, monkeypatch, records, profiles, grouping, *, relations=()):
    from novel.book import intent, resolve, verify

    a, b, z = [v["段号与原句"][0]["原句"] for v in records]
    monkeypatch.setattr(first, "FIRST", a + (b if a != b else "") + "见附件1第1段。" + "阴。" * 13)
    monkeypatch.setattr(first, "SECOND", z + "雨。" * 12)
    monkeypatch.setattr(second, "TASK", a)
    monkeypatch.setattr(second, "NEGATIVE", z)

    def answer(batch):
        if batch == 1:
            return dict(条目=records[:2], 段落覆盖=[dict(段号=1, 条目序号=[1, 2])], 待回查=[])
        return dict(
            条目=records[2:],
            段落覆盖=[dict(段号=2, 条目序号=[1]), dict(段号=3, 条目序号=[])],
            待回查=[],
        )

    monkeypatch.setattr(first, "answer", answer)
    case = request.getfixturevalue("source")
    service, store = second.d02(resolve, case)
    entries = list(zip(profiles, (1, 1, 2), (a, b, z), strict=True))
    groups = [second.group(entries[:2], grouping)] if grouping else []
    if relations:
        groups.append(second.group(entries[:2], "关联两项要求", relations=relations))
    data = second.proposal(*groups, second.group(entries[2:]))
    replay, gw = second.make_gateway(resolve, case, data, service, store)
    resolve.Resolution(gw, store, second.TARGET).execute(1)
    replay.finish()
    reply = third.report(
        third.line(1, 1, a),
        third.line(1, 2, b),
        third.line(2, 3, z),
        third.line(3, "无须登记", first.THIRD, "无须登记"),
    )
    third.send(verify, case, gw, "compare", reply)
    claim = fourth.claim(1, 2, z, "明确", records[-1]["类别"], [3], z)
    fourth.send(
        intent,
        (case, gw),
        "main",
        dict(整书意图=[claim], 叙述与阅读感受=[], 可变处和待辨处=[], 可见短版=[]),
    )
    return service, store


def item(
    n,
    p,
    quote,
    name,
    action,
    content,
    *,
    kind="设定",
    public="未说明",
    day="未说明",
    speaker="未说明",
):
    raw = first.entry(n, p, quote, kind, action)
    raw["原称与内容"].update(
        原称=name, 内容=content, 说者=speaker, 性质="要求" if kind == "未来硬要求" else "叙述"
    )
    raw["适用时点或章位"]["故事时间"] = day
    raw["谁知情与何时能公开"]["公开时点"] = public
    return raw


def test_case_D06_private_alias_does_not_reach_scene_or_fulfil_future(request, monkeypatch):
    from novel.memory.opening import Opening, Scene, planning, writer

    records = [
        item(1, 1, "小禾守住渡口。", "小禾", "守住", "渡口", public="开篇", day="开篇前"),
        item(2, 1, "小禾本名沈禾。", "沈禾", "本名", "沈禾", public="第8章"),
        item(1, 2, "沈禾须亲手将原账册交给许川。", "沈禾", "交出", "原账册", kind="未来硬要求"),
    ]
    people = [
        second.person(1, "小禾"),
        second.person(2, "沈禾"),
        second.person(3, "沈禾", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, people, "归为同一对象")
    receipt = Opening(svc, store).publish()
    s = receipt.actual
    plan = svc.db.read(lambda c: planning(c, s))
    assert len(plan.entities) == 1 and {m.spelling for m in plan.mentions} == {"小禾", "沈禾"}
    assert len([r for r in plan.records if r.kind == "要求" and r.state == "待办"]) == 1
    assert not any(r.kind == "事件" and r.action == "交出" for r in plan.records)
    scene = Scene(receipt.successors[0], records=(1, 2, 3))
    assert svc.db.read(lambda c: writer(c, s, scene)) == ()
    task = receipt.successors[0] + 1
    svc.db.write(
        lambda c: graph.add(
            c,
            svc.book,
            "planning",
            (graph.Task(task, "write", s.snapshot_id, "渡口", "P08", chapter=1),),
        )
    )
    active = replace(scene, task_id=task)
    public = svc.db.read(lambda c: writer(c, s, active))
    assert [r.name for r in public] == ["小禾"]
    assert "沈禾" not in repr(public) and "许川" not in repr(public)
    assert not svc.db.read(lambda c: writer(c, s, replace(active, cutoff=8)))


def test_case_D06_hearing_is_not_belief_and_neither_proves_a_fact(request, monkeypatch):
    from novel.memory.opening import Opening, happened, known, planning

    records = [
        item(1, 1, "第1日沈禾听闻船已失。", "沈禾", "听闻", "船已失", kind="前史", day="第1日"),
        item(2, 1, "第2日沈禾采信船已失。", "沈禾", "采信", "船已失", kind="前史", day="第2日"),
        item(1, 2, "船夫说船已失。", "船夫", "声称", "船已失", speaker="船夫"),
    ]
    records[2]["原称与内容"]["性质"] = "人物说法"
    people = [
        second.person(1, "沈禾"),
        second.person(2, "沈禾", category="事项"),
        second.person(3, "船夫") | {"说者": "船夫"},
    ]
    svc, store = commission(request, monkeypatch, records, people, "保持不同")
    s = Opening(svc, store).publish().actual
    plan = svc.db.read(lambda c: planning(c, s))
    assert [r.kind for r in plan.records] == ["认知", "认知", "说法"]
    who = plan.records[0].subject
    assert [k.stance for k in svc.db.read(lambda c: known(c, s, who, day=1))] == ["听闻"]
    assert [k.stance for k in svc.db.read(lambda c: known(c, s, who, day=2))] == ["听闻", "采信"]
    assert not svc.db.read(lambda c: happened(c, s, day=2))


@pytest.mark.parametrize(("action", "usage"), [("行使", 1), ("计划", 0)])
def test_case_D06_authorization_and_an_actual_exercise_are_separate(
    request, monkeypatch, action, usage
):
    from novel.memory.opening import Opening, planning

    records = [
        item(1, 1, "沈禾看守渡口。", "沈禾", "看守", "渡口", day="第1日"),
        item(
            2,
            1,
            "第2日沈禾授权许川取件，限2次。",
            "许川",
            "授权",
            "取件",
            day="第2日",
            speaker="沈禾",
        ),
        item(
            1,
            2,
            f"第3日许川依沈禾授权{action}取件。",
            "许川",
            action,
            "取件",
            kind="前史",
            day="第3日",
        ),
    ]
    records[1]["原称与内容"]["条件"] = "限2次"
    if not usage:
        records[2]["原称与内容"]["性质"] = "假想"
    people = [
        second.person(1, "沈禾"),
        second.person(2, "许川") | {"说者": "沈禾"},
        second.person(3, "许川", category="事项"),
    ]
    svc, store = commission(request, monkeypatch, records, people, "保持不同")
    service = Opening(svc, store)
    receipt = service.publish()
    assert receipt == service.publish()
    plan = svc.db.read(lambda c: planning(c, receipt.actual))
    (grant,) = plan.grants
    assert plan.records[1].speaker == plan.records[0].subject
    assert plan.records[1].subject == plan.records[2].subject
    assert grant.limit_count == 2 and grant.remaining == 2 - usage
    assert grant.delegation == "待证" and len(grant.exercises) == usage


def test_case_D06_unsupported_rights_scope_and_proposed_use_stay_pending():
    from novel.book.extract.protocol import Item
    from novel.memory.opening.model import classify, grant_terms

    for text in ("不限三次", "每月限两次", "仅三次，后改限一次", "限十次或二十次"):
        assert grant_terms(text)[0] is None
    assert grant_terms("限2次，不得转授") == (2, "禁止")
    proposed = item(1, 1, "要求许川行使取件权。", "许川", "行使", "取件")
    proposed["原称与内容"]["性质"] = "要求"
    assert classify(Item.model_validate(proposed)) == ("未决", "待证")


def test_case_D06_reject_cross_book_proof_and_incomplete_receipt(prepared):
    import sqlite3

    from novel.memory.opening import Opening

    (_, svc, store, _), _ = prepared
    service = Opening(svc, store)
    receipt = service.publish()
    with pytest.raises(ValueError, match="opening_already_published"):
        service.publish("second")
    with pytest.raises(sqlite3.IntegrityError):
        svc.db.write(
            lambda c: c.execute("UPDATE memory_evidence SET book_id='foreign' WHERE record_id=1")
        )
    with pytest.raises(sqlite3.IntegrityError):
        svc.db.write(lambda c: c.execute("DELETE FROM memory_evidence WHERE record_id=1").rowcount)
    assert service.publish() == receipt


@pytest.mark.parametrize("name, count", [("姜遇", 1), ("两人", 0)])
def test_case_D06_shared_mention_keeps_distinct_facts(request, monkeypatch, name, count):
    from novel.memory.opening import Opening, planning

    text = name + "在石窟修好水轮，又接手坊里的染房。"
    records = [
        item(1, 1, text, name, "修好", "水轮"),
        item(2, 1, text, name, "接手", "染房"),
        item(1, 2, "掌柜须如期交货。", "掌柜", "交货", "绢帛", kind="未来硬要求"),
    ]
    profiles = [
        second.person(1, name),
        second.person(2, name),
        second.person(3, "掌柜", category="事项"),
    ]
    svc, store = commission(
        request, monkeypatch, records, profiles, "归为同一对象" if count else "保持不同"
    )
    receipt = Opening(svc, store).publish()
    plan = svc.db.read(lambda c: planning(c, receipt.actual))
    assert len(plan.entities) == count
    assert {(r.action, r.subject) for r in plan.records if r.name == name} == {
        (a, 1 if count else None) for a in ("修好", "接手")
    }
    assert len([m for m in plan.mentions if m.spelling == name]) == 2
    assert Opening(svc, store).publish() == receipt


@pytest.mark.parametrize("case", ["共同提及", "异处", "重复", "保持不同", "互斥", "任期"])
def test_case_D06_linked_predicates_share_only_one_uncontested_occurrence(
    request, monkeypatch, case
):
    from novel.bootstrap.database import book_database
    from novel.memory.opening import Opening, planning
    from novel.workflow.lease import LeaseService

    first_text = last_text = "季青想修好旧琴，先须归还借来的刨子。"
    if case == "异处":
        first_text, last_text = "季青想修好旧琴。", "季青先须归还借来的刨子。"
    if case == "重复":
        first_text = last_text = "季青想修好旧琴，季青先须归还借来的刨子。"
    records = [
        item(1, 1, first_text, "季青", "想修好", "旧琴"),
        item(2, 1, last_text, "季青", "归还", "刨子", kind="未来硬要求"),
        item(1, 2, "琴师须如约登台。", "琴师", "登台", "舞台", kind="未来硬要求"),
    ]
    records[1]["关联事项"] = [
        dict(
            首项="2",
            次项="1",
            关系="先于",
            下界="未说明",
            上界="未说明",
            单位="未说明",
            启用条件="未说明",
        )
    ]
    edge = dict(来源候选号=2, 事项序号=1, 首项="2", 次项="1", 关系="先于", 时间锚="叙述章位")
    profiles = [
        second.person(1, "季青"),
        second.person(2, "季青"),
        second.person(3, "琴师", category="事项"),
    ]
    if case == "互斥":
        profiles[0]["互斥候选"] = [2]
    if case == "任期":
        profiles[0]["任期"], profiles[1]["任期"] = "旧任", "新任"
    grouping = "保持不同" if case == "保持不同" else None
    svc, store = commission(request, monkeypatch, records, profiles, grouping, relations=[edge])
    receipt = Opening(svc, store).publish()
    plan = svc.db.read(lambda c: planning(c, receipt.actual))
    a, b, _ = plan.records
    assert (a.action, a.state, b.action, b.state) == ("想修好", "已核", "归还", "待办")
    (rule,) = plan.conditions
    assert (rule.owner, rule.lhs, rule.rhs) == (b.id, b.id, a.id) and a.id != b.id
    mentions = [m for m in plan.mentions if m.spelling == "季青"]
    assert {m.record_id for m in mentions} == {a.id, b.id}
    assert (len({m.id for m in mentions}) == 1) == (case not in ("异处", "重复"))
    assert (a.subject, b.subject) == ((1, 1) if case == "共同提及" else (1, 2))
    assert len(plan.entities) == len({a.subject, b.subject})
    cfg = request.getfixturevalue("source")[0]
    svc.db.close()
    with book_database(cfg, svc.book) as db:
        assert Opening(LeaseService(db, svc.runtime), store).publish() == receipt
        assert db.read(lambda c: planning(c, receipt.actual)) == plan
