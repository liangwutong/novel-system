"""H16. Only visible, evidenced pre-state may follow a change of perspective."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from novel.core.material import Domain, Kind, RecordRef, Source, Span, TextVersion
from novel.verify import extract
from novel.workflow import graph
from novel.writing.draft.handoff import Candidate
from tests import test_planning_book as book
from tests import test_planning_chapter as planning
from tests.test_candidate_extract import answer, quote, statement
from tests.test_release_projection import approved
from tests.test_release_projection import comparison_for as comparison_for
from tests.test_release_projection import end as end
from tests.test_release_projection import fixture as fixture
from tests.test_release_projection import opened as opened
from tests.test_release_projection import planned as planned
from tests.test_release_projection import ready as ready
from tests.test_release_projection import released as released
from tests.test_release_projection import source as source
from tests.test_transfer import action, item

pytestmark = pytest.mark.offline


@pytest.fixture
def stage(request, monkeypatch, released):
    original = planning.proposal
    notice = getattr(request, "param", None) == "notice"
    if notice:
        initial = book.item

        def public(*args, **kw):
            if args[:2] == (2, 1):
                kw["public"] = "第1章"
            return initial(*args, **kw)

        monkeypatch.setattr(book, "item", public)

    def dual(prepared):
        data = original(prepared)
        data["场次与候选材料编号"].append(
            dict(视角="实体1", 停点="问过船期", 候选材料号=["M1", "R1"], 新消息=[], 执笔待决项=[])
        )
        if getattr(request, "param", None) == "shift":
            second = data["场次与候选材料编号"][-1]
            second["停点"] = "另起时段，三天前问过船期"
            data["场次与候选材料编号"].append(dict(second, 停点="问船资"))
        if notice:
            scene = data["场次与候选材料编号"][-1]
            scene["候选材料号"].append("M2")
            scene["新消息"] = [dict(来源="M2", 听者=["实体1", "读者"], 可说范围="原账册为原件。")]
        return data

    monkeypatch.setattr(planning, "proposal", dual)
    db, store, s, plan = approved(request.getfixturevalue("planned"))

    def open_stage(c):
        task = c.execute("SELECT max(task_id)+1 FROM tasks").fetchone()[0]
        graph.claim(c, s.book_id, plan.task, datetime.now(UTC))
        child = graph.Task(task, "prepare", s.snapshot_id, "场", "P08", plan.task, chapter=1)
        graph.add(c, s.book_id, "planning", (child,))
        return replace(plan, task=task)

    return db, store, s, plan.task, db.write(open_stage)


def previous(stage, lines, events, *, who="许川", pending=(), day=1, scene=1):
    from novel.verify.extract.ledger import Aggregate
    from novel.writing.scenes.model import Segment

    _, store, s, root, p = stage
    text = "\n".join(lines)
    writer = 800 + 3 * scene
    source = Source(Domain.CANDIDATE, s.book_id, writer, 1, p.branch)
    version = TextVersion.load(
        store, *(store.put(source, k, text.encode()) for k in (Kind.ORIGINAL, Kind.TEXT))
    )
    manifest = dict(scene=scene, last_scene=scene, calls=[dict(viewpoint=who, moment=day)])
    obj = Candidate(
        p.task, writer, 1, p.branch, 1, len(text), version, text, writer + 1, writer + 2, manifest
    )
    raw = answer(*events, coverage=range(1, len(lines) + 1))
    raw["未完"] = list(pending)
    spans = tuple(Span(i, 0, len(x)) for i, x in enumerate(lines, 1))
    b = extract.verify(extract.Extract.model_validate(raw), obj, 1, 1, spans)
    a = Aggregate(obj, spans, b.changes, b.doubts, b.unfinished, "a" * 64)
    return Segment(root, p.task, 2, 2, 1, "b" * 64, 5, 450, (a,))


def show(stage, segment, *, day=1):
    from novel.writing.release.projection import project

    db, store, s, _, plan = stage
    return db.read(
        lambda c: project(c, store, s, plan, scene=segment.first, segment=segment, moment=day)
    )


def test_case_H16_selected_group_keeps_own_stops_actions_and_rights(stage):
    from novel.writing.scenes.model import Segment

    _, _, _, root, p = stage
    seg = Segment(root, p.task, 1, 1, 1, "b" * 64, 12, 870, ())
    first = show(stage, seg)
    assert (first.minimum, first.maximum) == (12, 870)
    assert "许川收到原账册" in first.limits and first.stop == "目送渡船"
    assert "问过船期" not in "".join(b.text for b in (*first.blocks, *first.writer_blocks))
    joined = show(stage, replace(seg, last=2))
    assert joined.stop == "问过船期" and "目送渡船" in joined.limits
    s1, s2 = p.proposal.场次与候选材料编号
    mixed = p.proposal.model_copy(
        update={"场次与候选材料编号": [s1, s2.model_copy(update={"视角": "旁观"})]}
    )
    with pytest.raises(ValueError):
        show((*stage[:-1], replace(p, proposal=mixed)), replace(seg, last=2))
    with pytest.raises(ValueError):
        show(stage, replace(seg, root=root + 200))


@pytest.mark.parametrize("stage", ["shift"], indirect=True)
def test_case_H16_undated_shift_keeps_only_the_new_timeline(stage):
    from novel.writing.scenes import ranges

    hand = "沈禾把原账册递给许川，许川当场接过原账册。"
    said = "沈禾听见许川说今夜封船。"
    heard = dict(
        statement("知情", said),
        引句=[quote(said, 2)],
        主体="沈禾",
        对象="渡船",
        感知者=[],
        附项=dict(命题="今夜封船", 途径="听见许川说", 态度="听闻"),
    )
    seg = previous(stage, [hand, said], [item(hand), heard], who="沈禾", day=0)
    second = show(stage, seg, day=0)
    assert second.start == "从沈禾此刻可见的现场接起。"
    next_line = "三日前的街口，船夫伸出一只手。"
    unit = previous(stage, [next_line], [], who="沈禾", day=0, scene=2)
    third = show(stage, replace(seg, first=3, last=3, prior=seg.prior + unit.prior), day=0)
    assert third.start == next_line
    for view in (second, third):
        for block in (*view.blocks, *view.writer_blocks):
            assert "今夜封船" not in block.text and "许川持有原账册" not in block.text
    assert ranges(stage[-1], (0, 0, 0), {}, 3) == [(1, 1), (2, 3)]
    with pytest.raises(ValueError, match="mixed_time"):
        show(stage, replace(seg, first=1, prior=()), day=0)


def test_case_H16_departure_drops_private_conversation_and_stale_owner(stage):
    a = "沈禾把原账册递给许川，许川当场接过原账册。"
    b = "沈禾离开了渡口。"
    d = "许川低声说，今夜封船。"
    go = action(b, "沈禾", "位置", "离场", "已离场")
    said = dict(
        statement("言语", d),
        主体="许川",
        对象="船夫",
        附项=dict(命题="今夜封船", 来源="许川", 听者=["沈禾"]),
    )
    said.update(感知者=[dict(原称="沈禾", 所见所闻="今夜封船")], 引句=[quote(d, 3)])
    seg = previous(stage, [a, b, d], [item(a), dict(go, 引句=[quote(b, 2)]), said])
    view = show(stage, seg)
    for blocks in (view.blocks, view.writer_blocks):
        text = "".join(x.text for x in blocks)
        assert "许川持有原账册" in text and "离开了渡口" in text
        assert "今夜封船" not in text and "沈禾持有原账册" not in text
        assert "亲手" not in text and "许川收到原账册" not in text
    seam = view.writer_blocks[-1]
    assert seam.source == RecordRef(stage[2].book_id, "场接续", seg.parent, seg.epoch)
    assert seam.reason == seg.chain
    assert "今夜封船" not in view.start and view.stop == "问过船期"
    from novel.writing.release.projection import Assignment

    message = f"从{view.start}到{view.stop}。"
    assert view.accept(Assignment(给主笔的任务=message))
    assert not view.accept(Assignment(给主笔的任务=message + "他早就知道今夜封船。"))


def test_case_H16_no_change_and_partial_hearing_do_not_invent_knowledge(stage):
    from novel.writing.scenes.visible import carry

    db, _, s, _, p = stage
    line = "水声渐远，雨丝落在石级上。"
    seg = previous(stage, [line], [], who="沈禾")
    assert show(stage, seg).start == line
    state = db.read(lambda c: carry(c, s, p, seg, "许川", 1))
    assert line not in state.start and not state.lines


def test_case_H16_actual_listener_and_unfinished_work_are_not_shared_by_default(stage):
    from novel.writing.scenes.visible import carry

    db, _, s, _, p = stage
    a = "沈禾听见许川说原账册为原件。"
    b = "沈禾卷起一半的帘子。"
    heard = dict(
        statement("知情", a),
        主体="沈禾",
        对象="原账册",
        感知者=[],
        附项=dict(命题="原账册为原件。", 途径="听见许川说", 态度="听闻"),
    )
    pending = dict(事项="卷帘", 在场者=["沈禾", "船夫"], 已到哪一步="卷起一半", 引句=[quote(b, 2)])
    seg = previous(stage, [a, b], [heard], pending=[pending])

    def for_reader(name, day=1):
        return db.read(lambda c: carry(c, s, p, seg, name, day))

    mine = for_reader("沈禾")
    assert ("沈禾", "原账册为原件。") in mine.known and "卷起一半" in "".join(mine.lines)
    assert not for_reader("船夫").lines
    assert not for_reader("沈禾", 0).lines


@pytest.mark.parametrize("stage", ["notice"], indirect=True)
def test_case_H16_reader_has_already_seen_what_the_listener_only_partly_heard(stage):
    text = "沈禾只听见头三个字。许川轻声说，原账册为原件。"
    said = dict(
        statement("言语", text),
        主体="许川",
        对象="船夫",
        附项=dict(命题="原账册为原件。", 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻="原账册")],
    )
    segment = previous(stage, [text], [said], who="沈禾")
    page = show(stage, segment)
    assert "原账册为原件" not in page.start
    assert "原账册为原件" not in "".join(x.text for x in page.writer_blocks if x.slot == "本书原段")
    message = next(x.text for x in page.blocks if x.slot == "新消息与来源")
    assert "向读者传达“原账册为原件。”，是再次传达" in message
    assert (
        "向沈禾传达“原账册为原件。”" in message
        and "向沈禾传达“原账册为原件。”，是再次传达" not in message
    )


@pytest.mark.parametrize(
    "listener, observation, reverse, heard",
    [
        ("沈禾", "低头合上册子", False, "今夜停渡"),
        ("沈禾", "低头合上册子", True, "今夜停渡"),
        ("许川", "整段", False, "今夜停渡"),
        ("沈禾", "低头合上册子", False, "整段"),
        ("沈禾", "低头合上册子", False, "今夜停渡，明晨封桥"),
    ],
)
def test_case_H16_shared_quote_cannot_turn_an_action_into_hearing(
    stage, listener, observation, reverse, heard
):
    from novel.writing.release.projection import Assignment

    words = "今夜停渡，明晨封桥"
    text = f"许川向船夫交代：“{words}。”沈禾低头合上册子。"
    said = dict(
        statement("言语", text),
        主体="许川",
        对象="船夫",
        附项=dict(命题=words, 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻=text if heard == "整段" else heard)],
    )
    shut = action(text, "沈禾", "册子", "合上", "已合上", "低头合上册子")
    shut["感知者"] = [dict(原称="沈禾", 所见所闻=text if observation == "整段" else observation)]
    events = [shut, said] if reverse else [said, shut]
    view = show(stage, previous(stage, [text], events, who=listener))
    for blocks in (view.blocks, view.writer_blocks):
        material = "".join(x.text for x in blocks)
        assert ("明晨封桥" in material) == (heard == words)
        if observation != "整段":
            assert "低头合上册子" in material
        if heard != "整段":
            assert "今夜停渡" in material
    task = f"从{view.start}接着写，跟随沈禾，写到{view.stop}。"
    assert view.accept(Assignment(给主笔的任务=task))
    assert view.accept(Assignment(给主笔的任务=task + f"她已听清{words}。")) == (heard == words)
    if heard == "今夜停渡":
        assert not view.accept(Assignment(给主笔的任务=task + "她还听说了明晨封桥。"))


@pytest.mark.parametrize(
    "words, heard, complete",
    [("今夜停渡。", "今夜停渡", True), ("今夜停渡", "今夜停渡。", True), ("快，走", "快", False)],
)
def test_case_H16_small_hearing_differences_do_not_block_legal_drafting(
    stage, words, heard, complete
):
    from novel.writing.release.projection import Assignment

    text = "许川招呼沈禾：“" + words.rstrip("。") + "。”"
    said = dict(
        statement("言语", text),
        主体="许川",
        对象="沈禾",
        附项=dict(命题=words, 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻=heard)],
    )
    view = show(stage, previous(stage, [text], [said], who="沈禾"))
    for blocks in (view.blocks, view.writer_blocks):
        material = "".join(b.text for b in blocks)
        assert heard.rstrip("。") in material
        assert ("此前发言为" in material) == complete
        assert ("此前只听清" in material) != complete
    task = f"从{view.start}跟随沈禾，走到船边，写到{view.stop}。"
    assert view.accept(Assignment(给主笔的任务=task))
    assert view.accept(Assignment(给主笔的任务=task + f"沈禾听到{words}")) == complete


def test_case_H16_partial_listener_cannot_recover_a_negated_word_from_the_same_action(stage):
    text = "许川交代：“明晨不封桥。”沈禾低头合上册子。"
    said = dict(
        statement("言语", text),
        主体="许川",
        对象="船夫",
        附项=dict(命题="明晨不封桥", 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻="封桥")],
    )
    shut = action(text, "沈禾", "册子", "合上", "已合上")
    view = show(stage, previous(stage, [text], [said, shut], who="沈禾"))
    assert all("封桥" not in b.text for b in (*view.blocks, *view.writer_blocks))


def replay(stage, entries):
    from novel.writing.scenes.visible import carry

    db, _, snapshot, _, plan = stage
    parts = []
    for number, (day, event) in enumerate(entries, 1):
        seg = previous(stage, [event["引句"][0]["引句"]], [event], day=day, scene=number)
        parts.extend(seg.prior)
    current = replace(seg, first=number + 1, last=number + 1, prior=tuple(parts))
    return db.read(lambda c: carry(c, snapshot, plan, current, "沈禾", 2))


def test_case_H16_origin_equivalent_transfers_only_verified_possession(stage):
    stage[-1].graph.entities["拟议物件:竹牌"] = "物件"
    made = dict(
        action("沈禾做成竹牌，收进袖中。", "沈禾", "竹牌", "取得", "已取得", "取得竹牌"),
        前态="新制",
    )
    held = replay(stage, [(1, made)])
    assert "沈禾持有竹牌。" in held.lines
    handed = item("沈禾将竹牌交到许川手里。", name="竹牌")
    after = replay(stage, [(1, made), (2, handed)])
    assert "许川持有竹牌。" in after.lines and "沈禾持有竹牌。" not in after.lines
    unclear = replay(stage, [(1, dict(made, 后态="已刻好")), (2, handed)])
    assert "竹牌" not in unclear.moved and not any("持有竹牌" in line for line in unclear.lines)
    private = dict(
        action("许川做成竹牌，收进袖中。", "许川", "竹牌", "取得", "已经取得", "取得竹牌"),
        前态="新制",
    )
    unseen = replay(stage, [(1, private)])
    assert not any("竹牌" in line for line in unseen.lines) and "竹牌" not in unseen.start


def test_case_H16_distinct_observer_is_not_the_viewpoint(stage):
    text = "许川对船夫说，原账册为原件。另一位也叫沈禾的脚夫听得清楚。"
    said = dict(
        statement("言语", text),
        主体="许川",
        对象="船夫",
        附项=dict(命题="原账册为原件。", 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻="原账册为原件。")],
    )
    state = replay(stage, [(1, said)])
    assert ("读者", "原账册为原件。") in state.known
    assert ("沈禾", "原账册为原件。") not in state.known
    assert not any("原账册为原件" in line for line in state.lines)


def test_case_H16_distinct_dispatch_needs_a_new_proven_source(stage):
    other = item("另一个也叫沈禾的脚夫递出了原账册，许川伸手去接。", after="已交出")
    sent = item("沈禾把原账册递到许川跟前。", after="已交出")
    received = item("许川从沈禾手里接过原账册。")
    alone = replay(stage, [(1, other), (2, received)])
    assert "许川持有原账册。" not in alone.lines
    fresh = replay(stage, [(1, other), (2, sent), (2, received)])
    assert "许川持有原账册。" in fresh.lines


def test_case_H16_return_in_another_scene_at_identical_offsets_is_not_a_replay(stage):
    out = item("沈禾把原账册交给许川。")
    back = item("许川把原账册还给沈禾。", giver="许川", recipient="沈禾")
    back["前态"] = "许川持有"
    state = replay(stage, [(2, out), (2, back)])
    assert "沈禾持有原账册。" in state.lines and "许川持有原账册。" not in state.lines


def test_case_H16_flashback_arrival_cannot_reopen_later_departure(stage):
    leave = action("沈禾离开了渡口。", "沈禾", "位置", "离场", "已离场")
    arrive = action("沈禾抵达了渡口。", "沈禾", "位置", "入场", "已抵达")
    said = dict(
        statement("言语", "许川朝沈禾喊，今夜休航。"),
        主体="许川",
        对象="沈禾",
        附项=dict(命题="今夜休航", 来源="许川", 听者=["沈禾"]),
        感知者=[dict(原称="沈禾", 所见所闻="今夜休航")],
    )
    state = replay(stage, [(2, leave), (1, arrive), (2, said)])
    assert ("读者", "今夜休航") in state.known and ("沈禾", "今夜休航") not in state.known
    assert "今夜休航" not in "".join(state.lines)
