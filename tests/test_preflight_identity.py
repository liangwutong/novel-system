"""E08. A plan never identifies the actor, the affected object or the actual listener."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace as S

import pytest

from novel.commit.preflight.identity import bindings
from novel.memory import transfer
from novel.planning.actions.evidence import supports
from novel.verify.extract import Located
from novel.verify.extract.protocol import Doubt
from tests.test_candidate_extract import quote
from tests.test_transfer import action, page

pytestmark = pytest.mark.offline


def record(name, number, state="已核"):
    return S(
        name=name,
        subject=number,
        content="",
        target=None,
        speaker_name="",
        speaker=None,
        state=state,
    )


def resolve(chapter, *extra, doubts=(), db=None, last=0, active=None):
    memory = S(
        records=(record("沈禾", 1), record("正门", 2), record("许川", 3), record("侧门", 4), *extra)
    )
    return bindings(
        db,
        S(book_id="舟", last_chapter=last),
        S(graph=S(memory=memory)),
        S(candidate=chapter, changes=chapter.changes, doubts=doubts),
        active=active or {},
    )


def opens(line, who="沈禾", door="正门"):
    return action(line, who, door, "打开", "已打开", "正门已打开")


def test_case_E08_require_actual_actor_and_object_in_the_same_change(tmp_path):
    chapter = page(
        tmp_path,
        transfer,
        [
            opens("沈禾打开了正门。"),
            opens("许川打开了正门。", "许川"),
            opens("沈禾打开侧门。", door="侧门"),
            opens("来人打开正门。"),
            opens("门外的沈禾与另一个沈禾先后推开正门。"),
            opens("小禾打开正门。", "小禾"),
            opens("阿七打开正门。", "阿七"),
            opens("老船工打开正门。", "老船工"),
        ],
    )
    valid = resolve(
        chapter,
        record("小禾", 1, "待办"),
        record("阿七", 1),
        record("阿七", 3),
        record("老船工", 1, "待证"),
    )
    plan = S(执行者=["实体1"], 对象=["实体2"])
    outcome = S(对象=["实体2"], 受众=[])
    assert [valid(plan, outcome, row) for row in chapter.changes] == [
        True,
        False,
        False,
        False,
        False,
        True,
        False,
        False,
    ]
    first, other = chapter.changes[:2]
    assert not valid(plan, outcome, replace(first, item=other.item))
    outcome.对象 = []
    assert not valid(plan, outcome, chapter.changes[2])
    plan.执行者.append("实体3")
    assert not valid(plan, outcome, chapter.changes[0])


def test_case_E08_doubt_applies_to_the_occurrence_not_the_whole_name(tmp_path):
    chapter = page(tmp_path, transfer, [opens("沈禾打开正门。"), opens("沈禾回头，再度打开正门。")])
    doubt = Located(
        (1, 1),
        Doubt(所疑="同名称呼", 可能所指=[], 引句=[quote("沈禾")]),
        (chapter.version.locate(1, "沈禾").unique(),),
    )
    valid = resolve(chapter, doubts=(doubt,))
    assert [valid(S(执行者=["实体1"]), S(对象=["实体2"]), row) for row in chapter.changes] == [
        False,
        True,
    ]


def test_case_E08_do_not_assign_a_plan_proposal_until_its_actual_binding(tmp_path):
    chapter = page(tmp_path, transfer, [opens("阿七打开正门。", "阿七")])
    (row,) = chapter.changes
    key = "拟议人物:阿七"
    plan, result = S(执行者=[key]), S(对象=["实体2"])
    assert not resolve(chapter)(plan, result, row)
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE chapter_entities(book_id,chapter,proposal,entity_id);
            CREATE TABLE chapter_mentions(book_id,chapter,spelling,entity_id);
            INSERT INTO chapter_entities VALUES('舟',1,'拟议人物:阿七',5),('舟',2,'拟议人物:阿七',6);
            INSERT INTO chapter_mentions VALUES('舟',1,'阿七',5),('别书',1,'阿七',6);
        """)
        # A later split removes this occurrence from the effective projection only.
        active = {"阿七": ("实体5",)}
        valid = resolve(chapter, db=db, last=1, active=active)
        assert not resolve(chapter, db=db, last=1, active={})(plan, result, row)
        assert valid(plan, result, row) and valid(S(执行者=["实体5"]), result, row)
        assert not resolve(chapter, db=db, last=2, active=active)(plan, result, row)
    finally:
        db.close()


def test_case_E08_distinguish_knower_speaker_listener_and_promisor(tmp_path):
    spoken = dict(
        opens("沈禾对许川说正门开了。"),
        种类="言语",
        附项=dict(命题="正门已打开", 来源="亲见", 听者=["许川"]),
    )
    heard = dict(
        opens("许川听说正门已打开。", "许川"),
        种类="知情",
        附项=dict(命题="正门已打开", 途径="听闻", 态度="听闻"),
    )
    agreed = dict(
        opens("沈禾向许川保证会打开正门。"),
        种类="约定",
        附项=dict(性质="承诺", 条件="无", 期限="今夜", 进展="答应"),
    )
    chapter = page(tmp_path, transfer, [spoken, heard, agreed])
    valid = resolve(chapter)
    shen, xu = S(执行者=["实体1"]), S(执行者=["实体3"])
    out = S(对象=["实体2"], 受众=["实体3"])
    said, learned, promise = chapter.changes
    assert valid(shen, out, said) and not valid(xu, out, said)
    assert not valid(shen, S(对象=["实体2"], 受众=["实体1"]), said)
    assert valid(xu, out, learned) and not valid(shen, out, learned)
    assert valid(shen, out, promise) and not valid(xu, out, promise)


@pytest.mark.parametrize(
    "observer,what,accepted",
    [
        ("孟岚", "孟岚眼看着那团纸在香炉里化作灰烬", True),
        ("阿岚", "阿岚亲眼看见信纸烧完", True),
        ("孟岚", "孟岚盯着纸上那行字，直到最后一笔卷成焦灰才松开拳头", True),
        ("严骥", "严骥亲眼看见信纸烧完", False),
        ("孟岚", "孟岚次日才听说信纸已经烧完", False),
        ("孟岚", "孟岚并未亲眼看见焚信", False),
        ("孟岚", "孟岚背过身，没看到信纸烧完", False),
        ("孟岚", "孟岚背过身，严骥亲眼看见信纸烧完", False),
    ],
)
def test_case_E08_named_witness_is_an_observed_role(tmp_path, observer, what, accepted):
    text = f"裴远将密信投入炉中。{what}。"
    change = action(text, "裴远", "密信", "销毁", "已烧完", "密信已毁")
    change["感知者"] = [dict(原称=observer, 所见所闻=what)]
    chapter = page(tmp_path, transfer, [change])
    valid = resolve(
        chapter,
        record("裴远", 5),
        record("密信", 6),
        record("孟岚", 7),
        record("阿岚", 7),
        record("严骥", 8),
    )
    plan = S(执行者=["实体5"], 可改范围=S(保留边界="须由孟岚亲眼见证"))
    outcome = S(对象=["实体6"], 受众=["实体7"])
    assert valid(plan, outcome, chapter.changes[0]) is accepted


@pytest.mark.parametrize(
    "text,observers,accepted",
    [
        ("沈禾答应当众开门。等众人散尽，才私下打开正门。", [], False),
        ("众人要求公开启门。沈禾却只带许川私下打开正门。", [], False),
        ("沈禾当众打开正门。", [], True),
        ("沈禾打开正门，众人随即一拥而入。", [("众人", "众人随即一拥而入")], True),
    ],
)
def test_case_E08_public_is_a_condition_on_the_event_not_the_intention(
    tmp_path, text, observers, accepted
):
    change = opens(text)
    change["感知者"] = [dict(原称=name, 所见所闻=what) for name, what in observers]
    chapter = page(tmp_path, transfer, [change])
    (row,) = chapter.changes
    plan = S(执行者=["实体1"], 可改范围=S(保留边界="须当众打开正门"))
    result = S(对象=["实体2"], 受众=[], 动作="打开", 场合="不限", 完成标准="正门已打开")
    assert resolve(chapter)(plan, result, row)
    assert supports(row, result, plan.可改范围.保留边界) is accepted


def test_case_E08_local_receipt_needs_all_three_roles(tmp_path):
    from tests.test_transfer import item

    chapter = page(
        tmp_path,
        transfer,
        [
            item("许川从沈禾手中收到铜印。", name="铜印"),
            item("严骥从沈禾手中收到铜印。", name="铜印", recipient="严骥"),
            item("许川从严骥手中收到铜印。", name="铜印", giver="严骥"),
            item("许川从沈禾手中收到木印。", name="木印"),
        ],
    )
    valid = resolve(chapter, record("铜印", 5), record("木印", 6), record("严骥", 7))
    a, r = S(执行者=["实体1"]), S(对象=["实体5"], 受众=["实体3"])
    assert [valid(a, r, row) for row in chapter.changes] == [True, False, False, False]


@pytest.mark.parametrize(
    "name,kind,state,confirmed",
    [
        ("岑叔", "人物", "已持有", True),
        ("他", "人物", "已持有", False),
        ("待辨", "人物", "已持有", False),
        ("岑叔", "物件", "已持有", False),
        ("岑叔", "势力", "已取得", False),
    ],
)
def test_case_E08_acquisition_needs_a_person_and_distinct_identified_item(
    tmp_path, name, kind, state, confirmed
):
    text = f"{name}用残料制成一枚竹牌，收进袖中。"
    claim = dict(action(text, name, "竹牌", "取得", state, "取得竹牌"), 前态="新制")
    page1 = page(tmp_path, transfer, [claim])
    (row,) = page1.changes
    key = f"拟议{kind}:{name}"
    obj = "拟议物件:竹牌"
    plan = S(graph=S(memory=S(records=()), entities={key: kind, obj: "物件"}))
    args = (S(执行者=[key]), S(对象=[obj]), row)

    def supported(db=None, last=0, doubts=(), verdict=None):
        return bindings(
            db,
            S(book_id="舟", last_chapter=last),
            plan,
            S(candidate=page1, changes=page1.changes, doubts=doubts),
            active={},
            verdict=verdict,
        )(*args)

    assert supported() is confirmed
    doubtful = Located(
        (1, 2),
        Doubt(所疑="来人身份未定", 可能所指=[], 引句=[quote(name)]),
        (page1.version.locate(1, name).unique(),),
    )
    assert not supported(doubts=(doubtful,))
    if confirmed:
        db = sqlite3.connect(":memory:")
        try:
            db.executescript("""
                CREATE TABLE chapter_entities(book_id,chapter,proposal,entity_id);
                CREATE TABLE chapter_mentions(book_id,chapter,spelling,entity_id);
                INSERT INTO chapter_mentions VALUES ('舟',1,'岑叔',NULL);
            """)
            assert not supported(db, 1)
            from novel.verify.review.protocol import Introduction, Pass

            confirmed_here = Pass.model_construct(
                依据=[
                    Introduction(
                        类型="登场", 编号=1, 首次变化号=1, 角色="主体", 原称=name, 类别=kind
                    )
                ]
            )
            assert supported(db, 1, verdict=confirmed_here)
            db.execute("UPDATE chapter_mentions SET entity_id=7")
            assert not supported(db, 1, verdict=confirmed_here)
        finally:
            db.close()


@pytest.mark.parametrize("marked", [True, False])
def test_case_E08_namesake_does_not_inherit_an_older_identity(tmp_path, marked):
    from novel.verify.review.protocol import Introduction, Pass

    chapter = page(
        tmp_path,
        transfer,
        [
            opens("新招的另一名沈禾打开了正门。"),
            opens("次日，沈禾照旧打开正门。"),
        ],
    )
    graph = S(memory=S(records=(record("沈禾", 1), record("正门", 2))))
    debut = Introduction(类型="登场", 编号=1, 首次变化号=1, 角色="主体", 原称="沈禾", 类别="人物")
    valid = bindings(
        None,
        S(book_id="舟", last_chapter=0),
        S(graph=graph),
        S(candidate=chapter, changes=chapter.changes, doubts=()),
        active={},
        verdict=Pass.model_construct(依据=[debut] if marked else []),
    )
    assert [valid(S(执行者=["实体1"]), S(对象=["实体2"]), r) for r in chapter.changes] == [
        False,
        True,
    ]


def test_case_E08_shorter_known_name_is_not_evidence_inside_another_identity(tmp_path):
    chapter = page(
        tmp_path,
        transfer,
        [
            opens("沈禾川打开了正门。"),
            opens("沈禾在沈家巷口打开正门。"),
            opens("沈禾打开了院落正门。"),
        ],
    )
    valid = resolve(chapter, record("沈禾川", 5), record("院落正门", 6))
    assert [valid(S(执行者=["实体1"]), S(对象=["实体2"]), r) for r in chapter.changes] == [
        False,
        True,
        False,
    ]
    # A separately verified longer alias of the same entity is not a conflict.
    same = resolve(chapter, record("沈禾川", 1), record("院落正门", 2))
    assert all(same(S(执行者=["实体1"]), S(对象=["实体2"]), row) for row in chapter.changes)
