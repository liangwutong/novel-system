"""Active synthetic readings. Exercise publication, P01 and replay, not model accuracy."""

import json

import pytest

from novel.memory import opening, transfer
from novel.memory.replay.projection import project
from novel.planning.book import materials
from novel.workflow import graph
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_active_intent import interpret
from tests.test_commission_extract import THIRD
from tests.test_commission_intent import claim
from tests.test_commission_resolve import group, person, proposal
from tests.test_commission_verify import line, report
from tests.test_opening_memory import item

pytestmark = pytest.mark.offline


def fact(n, sentence, name, verb, content, *, observer=None, negative=False, **options):
    row = item(1 + (n - 1) % 2, 1 + (n - 1) // 2, sentence, name, verb, content, **options)
    if observer:
        row["谁知情与何时能公开"]["知情者"] = observer
    if negative:
        row["原称与内容"]["否定"] = "是"
    if "speaker" in options:
        row["原称与内容"]["性质"] = "人物说法"
    return row


def quote(row):
    return row["段号与原句"][0]["原句"]


@pytest.fixture
def batches(records):
    def reply(n):
        coverage = [dict(段号=n, 条目序号=[1, 2])]
        if n == 2:
            coverage.append(dict(段号=3, 条目序号=[]))
        return dict(条目=records[:2] if n == 1 else records[2:], 段落覆盖=coverage, 待回查=[])

    # Match the existing two-batch tape. Only the four clauses are evidence.
    a, b, c, d = map(quote, records)
    return a + b + "见附件1第1段。" + "阴。" * 13, c + d + "雨。" * 12, reply


@pytest.fixture
def published(records, chain):
    book, reopen, queue, _ = chain
    entries = {}
    names = set()
    for n, row in enumerate(records, 1):
        info = row["原称与内容"]
        name = info["原称"]
        kind = "事项" if name in names else "物件" if info["动作"] == "出自" else "人物"
        names.add(name)
        profile = person(n, name, category=kind) | {"说者": info["说者"]}
        entries[n] = profile, row["段号与原句"][0]["段号"], quote(row)
    with reopen() as (_, story, resolve, check):
        for part in resolve.schedule():
            ids = resolve._load(part)[0].request.payload["aliases"]
            queue.append(("I02", proposal(group([entries[i] for i in ids]))))
            resolve.execute(part)
        verdicts = [line(p, i, text) for i, (_, p, text) in entries.items()]
        queue.append(("I03", report(*verdicts, line(3, "无须登记", THIRD, "无须登记"))))
        check.execute(*check.schedule())
        source = quote(records[3])
        note = claim(1, 2, source, "明确", records[3]["类别"], [4], source)
        queue.append(
            ("I04", dict(整书意图=[note], 叙述与阅读感受=[], 可变处和待辨处=[], 可见短版=[]))
        )
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        assert not queue and not worker.schedule()
        receipt = opening.Opening(check.service, check.store).publish()
    with reopen() as (db, _, _, check):
        assert receipt == opening.Opening(check.service, check.store).publish()
        source = db.read(lambda c: materials.read(c, book, check.store))
        packets = materials.blocks(source, {"mode": "main"}, [])
        (state,) = (json.loads(p.text) for p in packets if p.slot == "开场")
        assert [r["candidate"] for r in state["正式记录"]] == [1, 2, 3, 4]
        yield db, receipt, source, state


@pytest.mark.parametrize(
    "records",
    [
        [
            fact(
                1, "林舟手中还握着寒烟剑。", "林舟", "持有", "寒烟剑", day="开篇前", public="开篇"
            ),
            fact(2, "寒烟剑出自师父。", "寒烟剑", "出自", "师父", day="开篇前"),
            fact(
                3,
                "林舟次日把寒烟剑交给妹妹阿宁。",
                "林舟",
                "交给",
                "寒烟剑",
                kind="未来硬要求",
                observer="阿宁",
            ),
            fact(4, "三年后，林舟被阿宁用这柄剑救下。", "阿宁", "救下", "林舟", kind="未来硬要求"),
        ]
    ],
)
def test_case_D06_story_roles_handoff_before_rescue(published):
    db, receipt, source, state = published
    s = receipt.actual
    held, sword, gift, rescue = source.plan.records
    assert held.target == sword.subject == gift.target
    assert gift.subject == held.subject == rescue.target
    assert rescue.subject != held.subject and rescue.name == "阿宁"
    assert source.required == [3, 4] and not state["知情"]
    assert {r.id for r in db.read(lambda c: opening.happened(c, s))} == {1, 2}
    view = transfer.View(db.read(lambda c: transfer.initial(c, s)))
    assert view.amount(f"实体{held.target}", "持有", f"实体{held.subject}") == 1
    assert view.amount(f"实体{held.target}", "持有", f"实体{rescue.subject}") == 0
    task = receipt.successors[0] + 1
    db.write(
        lambda c: graph.add(
            c,
            s.book_id,
            "planning",
            (graph.Task(task, "prepare", s.snapshot_id, "林宅", "P08", chapter=1),),
        )
    )
    lines = db.read(lambda c: opening.writer(c, s, opening.Scene(task, (1, 2, 3, 4))))
    assert [q.text for q in lines] == ["林舟手中还握着寒烟剑。"]


@pytest.mark.parametrize(
    "records",
    [
        [
            fact(
                1,
                "陆沉告诉苏晚，顾川已经战死。",
                "陆沉",
                "告诉",
                "顾川已经战死",
                speaker="陆沉",
                day="开篇前",
            ),
            fact(2, "苏晚信以为真。", "苏晚", "采信", "顾川已经战死", kind="前史", day="开篇前"),
            fact(3, "顾川此时隐身敌营。", "顾川", "藏身", "敌营", kind="开场"),
            fact(
                4,
                "日后苏晚才会亲眼见到顾川。",
                "苏晚",
                "见到",
                "顾川",
                kind="未来硬要求",
                observer="苏晚",
            ),
        ]
    ],
)
def test_case_D06_story_roles_hearsay_is_not_a_death(published):
    db, receipt, source, state = published
    s = receipt.actual
    speech, belief, truth, later = source.plan.records
    assert speech.subject == speech.speaker != belief.subject
    assert later.subject == belief.subject and later.target == truth.subject
    assert [r["kind"] for r in state["正式记录"]] == ["说法", "认知", "事实", "要求"]
    assert [r.id for r in db.read(lambda c: opening.happened(c, s))] == [3]
    view = db.read(lambda c: project(c, s, ()))
    assert [(k.text, k.stance) for k in view.known(belief.subject)] == [("顾川已经战死", "采信")]
    assert not view.known(speech.speaker) and not view.known(truth.subject)


@pytest.mark.parametrize(
    "records",
    [
        [
            fact(1, "叶宁查清了当年旧案。", "叶宁", "查清", "旧案", kind="前史", day="开篇前"),
            fact(
                2,
                "叶宁知道父亲并没有背叛家族。",
                "父亲",
                "背叛",
                "家族",
                negative=True,
                observer="叶宁",
                day="开篇前",
            ),
            fact(3, "父亲知道旧案内情，获知时间未定。", "父亲", "了解", "内情", observer="父亲"),
            fact(4, "妹妹在另一次梦中获悉旧案。", "妹妹", "听闻", "旧案", day="另一次梦中"),
        ]
    ],
)
def test_case_E10_story_roles_negation_and_uncertain_clocks(published):
    db, receipt, source, state = published
    s = receipt.actual
    son, father, _, sister = source.plan.records
    assert state["正式记录"][1]["negative"] == "是"
    view = db.read(lambda c: project(c, s, ()))
    for actor in (father.subject, sister.subject):
        assert not db.read(lambda c, n=actor: opening.known(c, s, n))
        assert not view.known(actor)
    (observation,) = view.known(son.subject)
    assert observation.opening_record == father.id
    assert observation.negative == "是" and observation.subject == "父亲"
    assert not db.read(lambda c: project(c, s, (), day=1)).known(son.subject)
