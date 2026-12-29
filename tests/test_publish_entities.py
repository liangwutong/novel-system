"""E09. Identify a witnessed role, never a name inferred from the plot."""

import pytest

from novel.memory import transfer
from tests.test_publish import approved as approved
from tests.test_publish import assigned as assigned
from tests.test_publish import base as base
from tests.test_publish import closing as closing
from tests.test_publish import comparison_for as comparison_for
from tests.test_publish import end as end
from tests.test_publish import fixture as fixture
from tests.test_publish import library as library
from tests.test_publish import opened as opened
from tests.test_publish import passed as passed
from tests.test_publish import planned as planned
from tests.test_publish import ready as ready
from tests.test_publish import released as released
from tests.test_publish import source as source
from tests.test_publish import terminal_case as terminal_case
from tests.test_transfer import action, page

pytestmark = pytest.mark.offline


def test_case_E09_overhearing_has_no_implicit_knowledge(tmp_path):
    from novel.commit.publish import entities

    spoken = dict(
        action("沈禾对阿七说船已经到了。", "沈禾", "船", "开口", "声称到达"),
        种类="言语",
        附项=dict(命题="船到了", 听者=["阿七"], 来源="自称"),
        感知者=[dict(原称="阿七", 所见所闻="听见沈禾说船已经到了")],
    )
    heard = dict(
        action("阿七不信船到了。", "阿七", "船", "存疑", "存疑"),
        种类="知情",
        附项=dict(命题="船到了", 途径="听人说", 态度="存疑"),
    )
    said, learned = page(tmp_path, transfer, [spoken, heard], branch=None).changes
    attendees = list(entities.roles(said.item))
    assert ("听者", "阿七", "", "", "") in attendees
    assert ("感知者", "阿七", "听见沈禾说船已经到了", "", "") in attendees
    assert all(role != "知情者" for role, *_ in attendees)
    assert ("知情者", "阿七", "船到了", "听人说", "存疑") in entities.roles(learned.item)


def test_case_E09_only_proven_recipients_are_promoted(terminal_case):
    from novel.commit.publish import Publisher

    gate, req = terminal_case
    receipt = Publisher(gate).submit(req)
    assert receipt.mapping == ((1, 3),)

    def read(c):
        assert [
            tuple(r)
            for r in c.execute(
                "SELECT entity_id,kind,local_id,proposal FROM chapter_entities ORDER BY entity_id"
            )
        ] == [(1, "人物", None, None), (2, "物件", None, None), (3, "人物", 1, "拟议人物:许川")]
        rows = c.execute(
            """SELECT p.role,m.entity_id,m.spelling,s.start_cp,s.end_cp FROM event_participants p
            JOIN chapter_mentions m USING(book_id,chapter,mention_id)
            JOIN chapter_event_spans s ON (s.book_id,s.event_id,s.role,s.quote_no,s.segment_no)
                =(m.book_id,m.event_id,m.role,m.quote_no,m.segment_no)"""
        )
        data = {
            role: (n, name, gate.report.candidate.text[left:right])
            for role, n, name, left, right in rows
        }
        assert data["交出方"] == data["主体"] == (1, "沈禾", "沈禾")
        assert data["接收方"] == (3, "许川", "许川")
        assert data["对象"] == (2, "原账册", "原账册")
        assert c.execute("SELECT count(*) FROM chapter_mentions").fetchone()[0] == 3

    gate.db.read(read)
    assert Publisher(gate).submit(req).mapping == receipt.mapping
    gate.db.read(read)


def test_case_E09_duplicate_title_observers_stay_unresolved(approved, library):
    from novel.commit.publish import Publisher
    from tests import test_terminal_flow as t
    from tests.test_preflight import gate
    from tests.test_transfer import item

    line = "船夫回过头，许川从沈禾手里接过原账册，另一个船夫恰好路过。"
    delivery = dict(item(line), 感知者=[dict(原称="船夫", 所见所闻="有人经过")])
    checks = t.ordinary(approved, library, line, [delivery])
    t.send(approved, checks)
    service = gate(approved, checks)
    receipt = Publisher(service).submit(service.prepare("同称").request)
    assert receipt.mapping == ((1, 3),)

    def read(c):
        rows = list(
            c.execute("SELECT mention_id,entity_id FROM chapter_mentions WHERE spelling='船夫'")
        )
        assert len(rows) == 2 and rows[0][0] != rows[1][0] and all(r[1] is None for r in rows)
        assert not c.execute("SELECT 1 FROM event_participants WHERE role='知情者'").fetchone()
        seen = c.execute("""SELECT mention_id,observation FROM event_participants
            WHERE spelling='船夫' AND role='感知者'""").fetchone()
        assert tuple(seen) == (None, "有人经过")

    service.db.read(read)


def test_case_E09_quote_without_doubt_mentions_shields_only_that_occurrence(tmp_path):
    from novel.commit.publish import entities
    from novel.verify.extract import Located
    from novel.verify.extract.protocol import Doubt
    from tests.test_candidate_extract import quote
    from tests.test_transfer import item

    first = "许川从沈禾手里接过原账册。"
    other = "许川收起原账册。"
    book = page(
        tmp_path,
        transfer,
        [item(first), action(other, "许川", "原账册", "收起", "收好")],
        branch=None,
    )
    a, b = book.changes
    question = Doubt(所疑="身份待辨", 可能所指=["渡口来客"], 引句=[quote("许川")])
    here = book.version.locate(1, "许川").unique()
    there = book.version.locate(2, "许川").unique()
    doubt = Located((1, 1), question, (here,))
    assert not doubt.mentions and doubt.key == a.key
    key = "拟议人物:许川"
    _, supported, participants = entities.links(
        ((1, "change", a), (2, "change", b), (3, "doubt", doubt)),
        {a.key: {"接收方": {key}, "交出方": {"实体1"}}, b.key: {"主体": {key}}},
    )
    assert not supported.get(here.spans)
    assert key in supported[there.spans]
    assert "实体1" in supported[book.version.locate(1, "沈禾").unique().spans]
    assert (3, "提及", "许川", here.spans, "", "", "") in participants


def test_case_E09_only_same_scene_can_anchor_an_unplanned_holder(tmp_path):
    from collections import defaultdict
    from types import SimpleNamespace

    from novel.commit.publish import entities

    first = action("沈禾新制竹筹，刻字收好。", "沈禾", "竹筹", "取得", "已持有", "取得竹筹")
    second = action("沈禾削了一枚木签，装进袖子。", "沈禾", "木签", "取得", "已持有", "取得木签")
    rows = page(tmp_path, transfer, [first, second], branch=None).changes
    state = SimpleNamespace(
        review=SimpleNamespace(aggregate=SimpleNamespace(changes=rows)),
        scene_views=((1, 1, "实体1", "沈禾"), (2, 2, "实体4", "桑九")),
    )
    agreed = defaultdict(lambda: defaultdict(set))
    entities._custody(state, agreed)
    assert agreed == {rows[0].key: {"主体": {"实体1"}}}
