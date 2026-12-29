"""E10. Compare a locked projection with its earlier receipt and visible prefix."""

import pytest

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

pytestmark = pytest.mark.offline


def test_case_E10_earlier_position_does_not_expose_later_handoff(terminal_case):
    from novel.commit.publish import Publisher
    from novel.memory.replay.ledger import frames
    from novel.memory.replay.projection import project

    gate, req = terminal_case
    locked = Publisher(gate).submit(req).actual

    def read(c):
        from novel.storage.commit import _snapshot

        intake = _snapshot(c, gate.book, "intake1")
        before = project(c, intake, frames(c, gate.store, intake))
        assert not before.published and not before.view.assets and not before.reader
        pages = frames(c, gate.store, locked)
        current = project(c, locked, pages)
        assert current.published
        assert current.view.amount("实体2", "持有", "实体3") == 1
        assert current.view.amount("实体2", "持有", "实体1") == 0
        assert current.view.amount("实体2", "所有", "实体3") == 0
        assert current.view.amount("实体2", "持有", "拟议人物:许川") == 0
        assert current.reader[0].quote == gate.report.candidate.text
        assert current.events[0].event == pages[0].rows[0][0]
        assert not current.known(3)
        partial = project(c, locked, pages, cutoff=(1, 1, 2))
        assert [q.quote for q in partial.reader] == ["许川"]
        assert not partial.events
        for before in (
            partial,
            project(c, locked, pages, cutoff=(0, 0, 0)),
            project(c, req.expected, ()),
            project(c, locked, frames(c, gate.store, locked, through=0)),
        ):
            assert not before.view.events
            assert before.view.amount("实体2", "持有", "实体1") == 1
            assert before.view.amount("实体2", "持有", "实体3") == 0
            assert not before.known(3)
        with pytest.raises(ValueError):
            project(c, req.expected, pages)
        for invalid in ((1, 1, 10000), (2, 1, 1), (1, 0, 0), (0, 0, True)):
            with pytest.raises(ValueError):
                project(c, locked, pages, cutoff=invalid)

    gate.db.read(read)


def test_case_E10_perception_stays_with_its_recipient(approved, library, monkeypatch):
    from novel.commit.publish import Publisher
    from novel.memory.replay.ledger import frames
    from novel.memory.replay.projection import project
    from tests import test_terminal_flow as t
    from tests.test_preflight import gate
    from tests.test_transfer import item

    pickup = t.flow.pickup
    answer = pickup.answer

    def parts(*events):
        return dict(
            answer(*events),
            待辨=[dict(所疑="船夫的姓名", 可能所指=[], 引句=[pickup.quote("船夫")])],
            未完=[
                dict(
                    事项="等船",
                    在场者=["船夫"],
                    已到哪一步="仍在等",
                    引句=[pickup.quote("船夫还在等船。")],
                )
            ],
        )

    monkeypatch.setattr(pickup, "answer", parts)
    line = "许川从沈禾手里接过原账册，瞧见封皮有一处折角。船夫还在等船。"
    delivery = dict(item(line), 感知者=[dict(原称="许川", 所见所闻="封皮有一处折角")])
    checks = t.ordinary(approved, library, line, [delivery])
    t.send(approved, checks)
    run = gate(approved, checks)
    locked = Publisher(run).submit(run.prepare("一角").request).actual

    def read(c):
        pages = frames(c, run.store, locked)
        state = project(c, locked, pages)
        assert [(k.role, k.text, k.stance) for k in state.known(3)] == [
            ("感知者", "封皮有一处折角", "")
        ]
        assert not state.known(1)
        assert state.pending[0].row.item.事项 == "等船"
        assert state.unresolved[0].row.item.所疑 == "船夫的姓名"
        assert not state.unresolved[0].parties[0].entity
        assert not project(c, locked, pages, cutoff=(1, 1, 6)).known(3)
        # Participant rows are projections; changing them cannot create an observation.
        c.execute("UPDATE event_participants SET observation='另有密信' WHERE role='感知者'")
        with pytest.raises(ValueError, match="participant"):
            project(c, locked, pages)

    run.db.write(read)


def test_case_E10_story_time_branching_and_unknowns(tmp_path):
    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_candidate_extract import statement
    from tests.test_transfer import action, page

    route = dict(action("第三日沈禾到了渡口。", "沈禾", "渡口", "位置变化", "已抵达"), 时点="第3日")
    in_transit = dict(
        action("前一日沈禾向渡口出发。", "沈禾", "渡口", "位置变化", "在途"), 时点="第2日"
    )
    promise = dict(statement("约定", "沈禾答应明日交账。"), 时点="第2日")
    unknown = dict(
        action("日后沈禾又向渡口走去。", "沈禾", "渡口", "位置变化", "在途"), 时点="日后"
    )
    resource = dict(
        action("沈禾点清粮包，还剩六份。", "沈禾", "粮包", "盘点", "6"),
        种类="资源",
        前态="10",
        时点="第2日",
        附项=dict(批次="甲", 保管处="粮仓", 单位="份", 增减量="-4", 适用范围="公粮"),
    )
    office = dict(
        action("沈禾任司仓。", "沈禾", "司仓", "任职", "在任"),
        种类="任职",
        时点="第2日",
        附项=dict(职位="司仓", 组织="仓行", 授予方="官府", 性质="暂代", 任期="第3日"),
    )
    changes = page(
        tmp_path, transfer, [route, in_transit, promise, unknown, resource, office], branch=None
    ).changes
    events = tuple(
        Event(n, 1, 2, None, row, (Party("主体", "沈禾", 1), Party("对象", row.item.对象, 2)))
        for n, row in enumerate(changes, 1)
    )
    basis = transfer.Basis("舟", {}, (), (), ())
    second = derive(basis, events, day=2)
    assert "实体1" in second.view.travel and not second.view.positions
    assert len(second.view.agreements) == 1 and not second.view.credits
    assert [e.event for e in second.unresolved] == [4]
    assert list(second.resources.values())[0][0] == 6 and second.qualifications
    latest = derive(basis, events, day=4)
    assert latest.view.positions["实体1"].target == "实体2" and not latest.view.travel
    assert not latest.qualifications and latest.reader == ()


def test_case_E10_unknown_reception_path_is_not_a_disclosure(tmp_path):
    from dataclasses import replace

    from novel.memory import transfer
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_transfer import action, page

    news = dict(
        action("沈禾从船夫那里听说许川已过河。", "沈禾", "过河", "传话", "存疑"),
        种类="知情",
        时点="第2日",
        附项=dict(命题="许川已过河", 途径="船夫转述", 态度="存疑"),
    )
    row = page(tmp_path, transfer, [news], branch=None).changes[0]
    who = Party("知情者", "沈禾", 1, "许川已过河", "船夫转述", "存疑")
    event = Event(1, 1, 2, None, row, (who,))
    basis = transfer.Basis("舟", {}, (), (), ())
    assert not derive(basis, [event], day=1).known(1)
    known = derive(basis, [event], day=2).known(1)
    assert [(k.text, k.path, k.stance) for k in known] == [("许川已过河", "船夫转述", "存疑")]
    unresolved = derive(basis, [replace(event, parties=(replace(who, path="待证"),))], day=2)
    assert not unresolved.known(1) and unresolved.unresolved
