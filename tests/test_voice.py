"""H03. Real receipt replay first, then isolated same-visibility variations."""

from dataclasses import replace
from types import SimpleNamespace as S

import pytest

from novel.commit.publish import Publisher
from novel.core.material import MaterialError, Span, Versions
from novel.memory import continuity, transfer
from novel.memory.search.model import View, Visible
from tests.test_continue_chain import first_lock as first_lock
from tests.test_continue_chain import next_plan as next_plan
from tests.test_continue_chain import ordinary_first as ordinary_first
from tests.test_continue_chain import preflight
from tests.test_continue_chain import second_checked as second_checked
from tests.test_continue_chain import second_draft as second_draft
from tests.test_continuity import second_lock
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_H03_read_locked_turns_and_verify_public_origin(ordinary_case, tmp_path):
    from novel.memory import voice
    from tests.test_transfer import item, page

    gate, req = ordinary_case
    one = Publisher(gate).submit(req)
    two = second_lock(gate, req, one, True, "原件")

    def open_book(c):
        with pytest.raises(MaterialError):
            voice.read(c, gate.store, two.actual, receipt=one.receipt_id, day=2)
        return voice.read(c, gate.store, two.actual, receipt=two.receipt_id, day=2)

    index = gate.db.read(open_book)
    scene = voice.Scene(1, 3, 3, "渡口")
    info = index.plan(scene)
    assert info.contact.chapter == info.exchange.chapter == 2
    assert info.exchange.row.item.种类 == "称谓"
    v = View(two.actual, 1, "P08", 2, 3, 2, (), address="许川")
    # E13 proved that the listener heard a title. H01 must still authorise its presentation.
    proof = index.chain.visible(3).address(1, 3, 3, "渡口")
    assert proof.citation.quote == "许先生"
    assert not index.writer(scene, v).blocks()
    s = proof.citation.spans[0]
    packet = index.writer(scene, replace(v, allowed=(Visible((2, 1), 2, 2, s.start, s.end),)))
    assert packet.address.quote == "许先生"
    assert not packet.samples
    full = replace(v, allowed=(Visible((2, 1), 2, 2),))
    sent = index.writer(scene, full)
    assert sent.samples[0].quote.source.local_id == 2
    assert sent.samples[0].quote.quote == info.exchange.row.source.quote
    assert not index.writer(scene, full, seam=(sent.samples[0].quote,)).samples
    assert not index.writer(replace(scene, occasion="家宴"), full).address
    draft = page(tmp_path, transfer, [item("许川接过沈禾手中的原账册。")], book=gate.book)
    with pytest.raises(MaterialError):
        index.writer(scene, full, seam=(draft.changes[0].source,))
    with pytest.raises(MaterialError):
        index.writer(scene, replace(v, snapshot=one.actual))
    assert gate.db.read(open_book).writer(scene, full) == sent


def meeting(tmp_path, *, private="改走陆路", day=1):
    """Small fixed E10 participant maps isolate masks, namesakes and private information."""
    from novel.commit.publish.entities import roles
    from novel.memory import voice
    from novel.memory.replay.projection import Event, Party, derive
    from tests.test_candidate_extract import statement
    from tests.test_transfer import action, page

    def named(line, new, listener="许川", occasion="家宴"):
        return dict(
            statement("称谓", line),
            对象="许川",
            前态="未说明",
            后态=new,
            感知者=[],
            附项=dict(原称="许川", 新称=new, 听者=[listener], 所指="许川", 场合=occasion),
        )

    def say(line, speaker, listener):
        return dict(
            statement("言语", line),
            主体=speaker,
            对象=listener,
            前态="待证",
            后态="已说",
            感知者=[],
            附项=dict(命题="称呼", 听者=[listener], 来源="当面"),
        )

    rows = [
        named("沈禾对许川说：“许兄，趁热吃。”", "许兄"),
        say("许川朝沈禾一笑：“先给你盛。”", "许川", "沈禾"),
        named("沈禾私下对阿岑说：“许川这老狐狸！”", "老狐狸", "阿岑"),
        named("在公堂，沈禾只叫许川一声许大人。", "许大人", occasion="公堂"),
        dict(
            statement("关系", "沈禾与许川刻意装生分。"),
            对象="许川",
            前态="旧交",
            后态="旧交",
            感知者=[],
            附项=dict(方向="双方", 场合="家宴", 表现="刻意装生分"),
        ),
        named("沈禾朝许川欠身：“许先生，请。”", "许先生"),
        action("沈禾正清点行李，许川隔窗看见。", "沈禾", "行李", "清点", "点毕"),
        action(f"许川{private}，独自出发。", "许川", "行李", "出发", "在途"),
        dict(
            statement("知情", "许川听说船已到岸，半信半疑。"),
            主体="许川",
            对象="渡船",
            前态="未知",
            后态="听闻",
            感知者=[],
            附项=dict(命题="船已到岸", 途径="转述", 态度="存疑"),
        ),
        dict(
            statement("任职", "许川任渡口掌柜，有效至第一日。"),
            主体="许川",
            对象="掌柜",
            前态="未任",
            后态="在任",
            感知者=[],
            附项=dict(职位="掌柜", 组织="渡口", 授予方="未说明", 性质="正式", 任期="第1日"),
        ),
        named("沈禾向继任的许川问候：“许掌柜好。”", "许掌柜"),
        dict(
            say("沈禾心想，别耽误了渡船。", "沈禾", "沈禾"),
            附项=dict(命题="别耽误了渡船", 听者=[], 来源="心声"),
        ),
        dict(
            say("阿岑转述沈禾的意思给许川。", "阿岑", "许川"),
            对象="沈禾",
            附项=dict(命题="别耽误了渡船", 听者=["许川"], 来源="转述"),
        ),
    ]
    rows[6]["感知者"] = [dict(原称="许川", 所见所闻="清点行李")]
    snap = Versions("舟", "锁章", 1, 1, 2, 1, 1, 1, 1)
    chapter = page(tmp_path, transfer, rows, branch=None)
    events = []
    for i, row in enumerate(chapter.changes, 1):
        names = {"许川": 4 if i in (10, 11) else 3, "沈禾": 1, "阿岑": 5}
        parties = tuple(
            Party(role, name, names.get(name), text, path, stance)
            for role, name, text, path, stance in roles(row.item)
        )
        events.append(Event(i, 1, 2, 1, row, parties))
    assert len(events) == len(rows)
    projected = derive(transfer.Basis("舟", {}, (), (), ()), events, day=day)
    doc = chapter.version
    parts = tuple(doc.cite((Span(p.number, 0, p.end - p.start),)) for p in doc.paragraphs)
    projected.reader = parts
    # All events are on day one, including when tomorrow's view is requested.
    frame = S(chapter=1, receipt="1", memory=2, version=doc, moment=1, day_at=lambda _: 1)
    chain = continuity.Continuity(
        (frame,),
        projected,
        day,
        (1, len(parts), parts[-1].spans[-1].end),
        parts,
        (),
        (),
        (),
        frozenset({1, 3, 4, 5}),
    )
    index = voice.Index(snap, chain, {1: ("第三人称", "沈禾", 1)})
    allowed = tuple(Visible((1, n), 1, 1) for n in [1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13])
    return index, View(snap, 5, "P08", 1, 1, day, allowed, address="沈禾")


def test_case_H03_direct_address_is_not_a_remark_to_a_bystander_or_a_successor(tmp_path):
    from novel.memory import voice

    index, v = meeting(tmp_path)
    scene = voice.Scene(1, 3, 3, "家宴")
    private = index.plan(scene)
    assert private.contact.event == 7 and private.exchange.event == 6
    assert (
        private.similar.event == 6
        and index.plan(replace(scene, occasion="公堂")).similar.event == 4
    )
    assert any(k.stance == "存疑" for k in private.listener.knowledge)
    assert any("改走陆路" in e.row.source.quote for e in private.listener.experiences)
    assert not any("改走陆路" in e.row.source.quote for e in private.speaker.experiences)
    out = index.writer(scene, v)
    assert out.address.quote == "许先生"
    assert [s.quote.spans[0].paragraph for s in out.samples] == [6, 1]
    assert out.samples[1].reply.quote == "许川朝沈禾一笑：“先给你盛。”"
    assert index.writer(replace(scene, listener=5), v).address.quote == "老狐狸"
    assert index.writer(replace(scene, occasion="公堂"), v).address.quote == "许大人"
    successor = index.writer(voice.Scene(1, 4, 4, "家宴"), v)
    assert successor.address.quote == "许掌柜" and len(successor.samples) == 1
    office = ("渡口", "掌柜")
    assert not index.writer(replace(scene, office=office), v).address
    successor_scene = voice.Scene(1, 4, 4, "家宴", office=office)
    assert index.writer(successor_scene, v).address.quote == "许掌柜"
    thought = index.writer(voice.Scene(1, 1, 1, "船上", mode="心声"), v)
    expired, tomorrow = meeting(tmp_path, day=2)
    assert not expired.writer(successor_scene, tomorrow).address
    assert not expired.writer(successor_scene, tomorrow).samples
    assert thought.samples[0].quote.quote == "沈禾心想，别耽误了渡船。"
    assert not index.writer(
        voice.Scene(1, 1, 1, "船上", mode="心声"), replace(v, viewpoint=3, address="许川")
    ).samples
    relay = index.writer(voice.Scene(5, 3, 1, "渡口", mode="转述"), v)
    assert relay.samples[0].quote.quote == "阿岑转述沈禾的意思给许川。"
    assert len(index.writer(scene, v, seam=(out.samples[0].quote,)).samples) <= 1
    assert not index.writer(scene, replace(v, allowed=())).samples
    stale = tuple(replace(x, day=2, learned=2) for x in tomorrow.allowed)
    assert not expired.writer(scene, replace(tomorrow, allowed=stale)).samples


def test_case_H03_hidden_route_never_steers_writer_or_text_order(tmp_path):
    from novel.memory import voice

    displays = []
    for route in ("改走陆路", "悄悄坐船"):
        index, v = meeting(tmp_path, private=route)
        scene = voice.Scene(1, 3, 3, "家宴")
        result = index.writer(scene, v)
        displays.append([b.text for b in result.blocks()])
        assert not any(route in t or "船已到岸" in t for t in displays[-1])
        assert not index.writer(
            scene, replace(v, allowed=tuple(replace(i, learned=2) for i in v.allowed))
        ).samples
    assert displays[0] and displays[0] == displays[1]


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_H03_authorized_narration_reopens_two_adjacent_actual_locks(
    second_draft, second_checked
):
    from novel.memory import search, voice
    from novel.workflow import graph
    from tests.continuation_fixtures import line

    gate, req = preflight(second_draft, second_checked)
    lock = Publisher(gate).submit(req)
    snapshot = lock.actual

    def tasks(c):
        graph.create(c, gate.book, "scene3", snapshot.snapshot_id)
        graph.add(
            c,
            gate.book,
            "scene3",
            (
                graph.Task(5911, "prepare", snapshot.snapshot_id, "渡口", "P08", chapter=3),
                graph.Task(5912, "prepare", snapshot.snapshot_id, "起点", "P07", chapter=3),
            ),
        )

    gate.db.write(tasks)
    v = View(
        snapshot,
        5911,
        "P08",
        2,
        1,
        1,
        (Visible((1, 1), 1, 1), Visible((2, 1), 1, 1)),
        address="沈禾",
    )
    auth = [v]
    scope = search.Search(gate.db, gate.store, lambda c, t: auth[0])
    scene = voice.Scene(1, 1, 1, "渡口", mode="旁白")
    try:
        current = voice.for_task(scope, 5911, scene)
        assert current.samples[0].quote.quote == line(2)
        previous = voice.for_task(scope, 5911, scene, seam=(current.samples[0].quote,))
        assert previous.samples[0].quote.quote == line(1)
        from novel.memory.continuity import News

        first = News(1, v.allowed[-1])
        update = voice.for_task(scope, 5911, scene, news=(first,))
        assert [m.quote for m in update.news] == [line(2)]
        assert all(x.quote.quote != line(2) for x in update.samples)
        assert [b.text for b in update.blocks() if b.slot == "新消息与来源"] == [line(2)]
        auth[0] = replace(v, allowed=(v.allowed[0],))
        with pytest.raises(MaterialError):
            voice.for_task(scope, 5911, scene, news=(first,))
        auth[0] = View(snapshot, 5912, "P07", 2, None)
        private = voice.for_task(scope, 5912, scene)
        assert isinstance(private, voice.Reunion)
        assert private.speaker.possessions
        auth[0] = None
        with pytest.raises(MaterialError):
            voice.for_task(scope, 5911, scene)
    finally:
        scope.close()
