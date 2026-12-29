"""N07. A memory revision cannot alter original text, past calls or unrelated mentions."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.commit.publish.entities import roles
from novel.memory import transfer
from novel.memory.correction.model import Effect
from novel.memory.replay.projection import Event, Party, derive
from tests.test_knowledge_memory import PLAIN, speech
from tests.test_transfer import action, item, page

pytestmark = pytest.mark.offline
PEOPLE = {"沈禾": 1, "许川": 2, "老吴": 3, "原账册": 4, "渡口": 5, "桥头": 6}
BASE = transfer.Basis("舟", {}, (), (), ())


def event(n, row, day=1):
    people = tuple(
        Party(role, name, PEOPLE.get(name), text, path, stance)
        for role, name, text, path, stance in roles(row.item)
    )
    return Event(n, row.source.source.local_id, 2, day, row, people)


def test_case_N07_split_removes_only_links_from_that_occurrence(tmp_path):
    from novel.memory.correction.overlay import apply

    book = page(
        tmp_path,
        transfer,
        [speech(1, 1, PLAIN, {2: PLAIN}), speech(2, 1, PLAIN, {2: PLAIN})],
        branch=None,
    )
    first, later = book.changes
    twin = replace(first, key=(2, 1))
    events = event(1, first), event(2, twin), event(3, later)
    fix = Effect("拆分", (1,), (first.source,), name="许川")
    changed, disputes = apply([book], events, ((3, 0, fix),))
    assert not disputes and changed[2] == events[2]
    for e in changed[:2]:
        assert e.memory == 3
        assert all(p.entity is None for p in e.parties if p.name == "许川")
        assert next(p for p in e.parties if p.name == "沈禾").entity == 1
    assert [k.event for k in derive(BASE, changed).known(2)] == [3]
    assert [k.event for k in derive(BASE, events).known(2)] == [1, 2, 3]
    assert changed[0].row is first and book.version.verify(first.source) == first.source.quote


def test_case_N07_flashback_needs_the_later_evidence_and_personal_access(tmp_path):
    from novel.memory.correction.overlay import apply
    from novel.memory.knowledge import Trace

    opening = page(tmp_path, transfer, [speech(1, 1, "放船", {})], branch=None)
    late = page(
        tmp_path,
        transfer,
        [dict(speech(2, 1, PLAIN, {2: PLAIN, 3: PLAIN}), 时点="第2日")],
        branch=None,
        chapter=2,
    )
    original = event(1, opening.changes[0])
    recalled = event(2, late.changes[0])
    late = SimpleNamespace(version=late.version, day_at=lambda _: 5)
    extra = Effect(
        "补叙",
        (),
        (recalled.row.source,),
        change=recalled.row,
        parties=recalled.parties,
        day=2,
        viewers=(2,),
    )
    edits = ((4, 0, extra),)
    for pages, stop in (([opening], None), ([opening, late], (2, 1, 2))):
        retained, _ = apply(pages, [original], edits, cutoff=stop)
        assert retained == [original]
    current, _ = apply([opening, late], [original], edits, day=2)
    assert current[0] == original and len(current) == 2
    added = current[-1]
    assert (added.event, added.memory, added.chapter, added.moment) == ((1 << 62) + 4, 4, 2, 2)
    assert added.scene_day == 5
    assert not derive(BASE, current, day=1).known(2)
    state = derive(BASE, current, day=2)
    assert [k.text for k in state.known(2)] == [PLAIN] and not state.known(3)
    trace = Trace(state, {1: opening.version, 2: late.version})
    assert trace.public(2) and not trace.public(3)
    assert late.version.verify(added.row.source) == recalled.row.source.quote


def test_case_N07_dispute_does_not_restore_an_earlier_owner_or_hide_unrelated_rights(tmp_path):
    from novel.memory.correction.overlay import apply, mask

    book = page(
        tmp_path,
        transfer,
        [
            item("许川从沈禾手里接过原账册。"),
            item("同一刻，老吴从许川手里接过原账册。", giver="许川", recipient="老吴"),
            action("许川证实老吴第3日才拿到原账册。", "许川", "原账册", "证实", "第3日"),
        ],
        branch=None,
    )
    one, two, evidence = book.changes
    book = SimpleNamespace(version=book.version, day_at=lambda i: 2 if i == 1 else 3)
    events = [event(1, one, 2), event(2, two, 2), event(3, evidence, 3)]
    conflict = Effect("定稿冲突", (1, 2), (one.source, two.source))
    corrected = replace(two, item=two.item.model_copy(update={"时点": "第3日"}))
    clear = Effect(
        "解除",
        (2,),
        (two.source, evidence.source),
        change=corrected,
        parties=event(2, corrected).parties,
        day=3,
    )
    edits = ((3, 0, conflict), (4, 3, clear))
    base = replace(
        BASE,
        assets=(transfer.Asset("实体4", "原件"),),
        opening=tuple(transfer.Interest("实体4", right, "实体1") for right in ("持有", "所有")),
    )
    kept, blocked = apply([book], events, edits[:1])
    assert kept == [events[2]] and blocked == {3: tuple(events[:2])}
    state = derive(base, kept)
    state.disputes = blocked
    mask(state)
    assert not state.unresolved and not state.view.amount("实体4", "持有", "实体1")
    assert state.view.amount("实体4", "所有", "实体1") == 1
    assert apply([book], events, edits, cutoff=(1, 2, two.source.spans[0].end))[1] == blocked
    current, disputes = apply([book], events, edits)
    assert not disputes and current[1].moment == 3
    assert derive(base, current, day=2).view.amount("实体4", "持有", "实体2") == 1
    assert derive(base, current, day=3).view.amount("实体4", "持有", "实体3") == 1
    assert current[0] == events[0] and current[1].memory == 4
    with pytest.raises(ValueError):
        apply([book], events, (edits[0], (4, 3, replace(clear, events=(3,)))))
    assert apply([book], events, edits[:1], day=1)[1] == {}
    assert apply([book], events, ())[0] == events


def test_case_N07_replace_keeps_event_identity_and_a_later_move_keeps_the_previous_period(tmp_path):
    from novel.memory.correction.overlay import apply

    book = page(
        tmp_path,
        transfer,
        [
            action("沈禾到达渡口。", "沈禾", "渡口", "位置变化", "已抵达"),
            action("沈禾到达桥头。", "沈禾", "桥头", "位置变化", "已抵达"),
        ],
        branch=None,
    )
    first, last = book.changes
    book = SimpleNamespace(version=book.version, day_at=lambda i: 1 if i == 1 else 3)
    wrong = replace(first, item=first.item.model_copy(update={"后态": "在途"}))
    events = [event(1, wrong), event(2, last, 3)]
    fix = Effect(
        "更正", (1,), (first.source,), change=first, parties=event(1, first).parties, day=1
    )
    moved = Effect("变化", (1, 2), (first.source, last.source))
    updated, _ = apply([book], events, ((3, 0, fix), (4, 0, moved)))
    assert [e.event for e in updated] == [1, 2] and updated[0].memory == 3
    assert derive(BASE, events, day=1).view.travel["实体1"].target == "实体5"
    assert derive(BASE, updated, day=1).view.positions["实体1"].target == "实体5"
    current = derive(BASE, updated, day=3)
    assert current.view.positions["实体1"].target == "实体6"
    assert current.view.ended[-1].target == "实体5"


def test_case_N07_mask_position_and_only_the_disputed_lot(tmp_path):
    from novel.memory.correction.overlay import apply, mask
    from tests.test_resource_memory import change, opening

    book = page(
        tmp_path,
        transfer,
        [
            action("沈禾已到渡口。", "沈禾", "渡口", "位置变化", "已抵达"),
            action("沈禾仍在渡口。", "沈禾", "渡口", "位置变化", "已抵达"),
            action("沈禾同时已到桥头。", "沈禾", "桥头", "位置变化", "已抵达"),
            opening(10),
            opening(8),
            opening(9),
            change("沈禾核实东仓乙批粮实存三份。", "实存", 0, 3, 3, batch="乙批"),
        ],
        branch=None,
    )
    events = [event(i, row, 1 if i in (1, 4, 7) else 2) for i, row in enumerate(book.changes, 1)]

    def conflict(revision, i, j):
        return (
            revision,
            0,
            Effect("定稿冲突", (i, j), tuple(events[n - 1].row.source for n in (i, j))),
        )

    kept, blocked = apply([book], events, (conflict(3, 2, 3), conflict(4, 5, 6)))
    out = derive(BASE, kept)
    assert out.view.positions["实体1"].target == "实体5" and len(out.resources) == 2
    out.disputes = blocked
    mask(out)
    assert not out.view.positions and out.view.ended[0].target == "实体5"
    assert set(out.resources) == {(1, "粮", "乙批", "东仓", "份")}
    assert set(out.disputes) == {3, 4} and not out.unresolved


def test_case_N07_new_evidence_from_another_book_or_missing_mention_is_never_reused(tmp_path):
    from novel.memory.correction.overlay import apply

    book = page(tmp_path, transfer, [item("许川从沈禾手里接过原账册。")], branch=None)
    row = book.changes[0]
    earlier = event(1, row)
    foreign = replace(row.source, source=replace(row.source.source, owner_id="别书"))
    fix = Effect("拆分", (1,), (row.source,), name="沈禾")
    with pytest.raises(ValueError):
        apply([book], [earlier], ((3, 0, replace(fix, proof=(foreign,))),))
    with pytest.raises(ValueError, match="ambiguous_correction_mention"):
        apply([book], [replace(earlier, row=replace(row, mentions=()))], ((3, 0, fix),))


def test_case_N07_other_role_is_bound_to_the_later_mention_in_the_same_sentence(tmp_path):
    from novel.memory.correction.overlay import apply
    from tests.test_scene_evidence import reply

    book = page(tmp_path, transfer, [reply(1)["变化"][0]], branch=None)
    row = book.changes[0]
    before = book.version.locate(1, "沈禾把原账册递给许川").unique()
    offered = replace(
        row,
        key=(2, 1),
        citations=(before,),
        mentions=tuple(q for q in row.mentions if q.spans[0].end <= before.spans[0].end),
    )
    claim = event(1, offered)
    receipt = event(2, row)
    edit = Effect("拆分", (1,), (before,), name="许川")
    revised, _ = apply([book], [claim, receipt], ((3, 0, edit),))
    assert all(not p.entity for p in revised[0].parties if p.name == "许川")
    assert revised[1] == receipt


def test_case_N07_later_resolution_locates_a_receipt_on_an_earlier_day(tmp_path):
    from novel.memory.correction.overlay import apply

    book = page(
        tmp_path,
        transfer,
        [
            item("许川从沈禾手里接过原账册。"),
            item("同一刻，老吴从许川手里接过原账册。", giver="许川", recipient="老吴"),
            action(
                "许川拿出票据，原来自己第一日就接了原账册。", "许川", "原账册", "核实", "已确认"
            ),
        ],
        branch=None,
    )
    first, second, proof = book.changes
    page_one = SimpleNamespace(version=book.version, day_at=lambda i: (1, 2, 3)[i - 1])
    wrong = replace(first, item=first.item.model_copy(update={"时点": "第2日"}))
    events = [event(1, wrong, 1), event(2, second, 2)]
    conflict = Effect("定稿冲突", (1, 2), (first.source, second.source))
    fix = Effect(
        "解除",
        (1,),
        (first.source, second.source, proof.source),
        change=first,
        parties=event(1, first).parties,
        day=1,
    )
    rows, blocked = apply([page_one], events, ((3, 0, conflict), (4, 3, fix)), day=1)
    assert not blocked and rows[0].moment == 1
    assert [e.event for e in derive(BASE, rows, day=1).events] == [1]
