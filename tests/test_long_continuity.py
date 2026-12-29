"""K03. Retain evidence across volumes without extending the current speaker's knowledge."""

from dataclasses import replace

import pytest

from novel.core.material import MaterialError
from novel.memory import search as h
from tests import test_next_volume as old
from tests.test_history_search import bind
from tests.test_history_search import book as book
from tests.test_history_search import first as first
from tests.test_history_search import history as history
from tests.test_learning_question import env as env
from tests.test_learning_question import q as q
from tests.test_next_volume import approved as approved
from tests.test_next_volume import assigned as assigned
from tests.test_next_volume import base as base
from tests.test_next_volume import closed as closed
from tests.test_next_volume import comparison_for as comparison_for
from tests.test_next_volume import first_lock as first_lock
from tests.test_next_volume import fixture as fixture
from tests.test_next_volume import library as library
from tests.test_next_volume import opened as opened
from tests.test_next_volume import ordinary_first as ordinary_first
from tests.test_next_volume import planned as planned
from tests.test_next_volume import ready as ready
from tests.test_next_volume import released as released
from tests.test_next_volume import source as source

pytestmark = pytest.mark.offline


def test_case_K03_early_origin_without_labels_and_bounded_reunion(history, book):
    from novel.memory.continuity import long

    old = "老衡招呼青芽上船。\n他把一把刻着荸荠的铜钥匙塞进夹层。\n青芽按紧木板。"
    near = "青芽又看见那把铜钥匙。"
    now = "老衡交还铜钥匙。柜底另有河道图。"
    lines = [old] + ["青芽拿走了老衡的铜钥匙。"] * 100 + [near, now]
    store, grant, auth = history(lines)
    # Only scene membership remains. The two namesakes in the middle are different people.
    notes = tuple(
        h.Note(
            (n, p),
            people=((1,), (), (2,))[p - 1] if n == 1 else (3, 4) if n <= 101 else (1, 2),
            scene=n,
        )
        for n in range(1, 104)
        for p in (range(1, 4) if n == 1 else (1,))
    )
    grant[0] = replace(grant[0], notes=notes)
    svc = h.Search(book.db, store, auth)
    query = h.Query("铜钥匙", people=(1, 2))
    hits = long.recall(svc, 77, query)
    assert tuple(x.quote for x in hits) == (old, near, now)
    snapshot = grant[0].snapshot
    bind(book, snapshot, role="P08", task=78)
    visible = "老衡交还铜钥匙。"
    actor = h.View(
        snapshot,
        78,
        "P08",
        103,
        2,
        11,
        (
            h.Visible((1, 2), 1, 12),
            h.Visible((102, 1), 10, 10),
            h.Visible((103, 1), 11, 11, 0, len(visible)),
        ),
        address="青芽",
    )
    current = [actor]
    reader = h.Search(book.db, store, lambda *_: current[0])
    assert tuple(q.quote for q in long.recall(reader, 78, query)) == (near, visible)
    current[0] = replace(actor, allowed=(h.Visible((103, 1), None, None), *actor.allowed))
    assert tuple(q.quote for q in long.recall(reader, 78, query)) == (near, visible)
    current[0] = replace(actor, day=12)
    assert tuple(q.quote for q in long.recall(reader, 78, query)) == (
        old.splitlines()[1],
        near,
        visible,
    )
    current[0] = None
    with pytest.raises(MaterialError, match="outside_scope"):
        long.recall(reader, 78, query)


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_K03_turn_back_from_next_volume_to_the_kept_promise(opened, closed):
    from novel.memory.continuity import long

    run, _, _ = closed
    receipt = old.transition(closed)
    snapshot = receipt.actual
    (task,) = receipt.successors
    marker = run.replay.resume()
    grant = h.View(snapshot, task, "P03", 4, None)
    svc = h.Search(run.service.db, run.store, lambda *_: grant)
    query = h.Query("原账册", people=(1,))
    result = long.for_task(svc, task, query, day=None, volume=1)
    assert result.receipt == str(receipt.receipt_id)
    assert result.snapshot == snapshot and result.goal(1).status == "尚未写明"
    (kept,) = result.promises
    assert kept.source.row.source.quote == old.PROMISE
    assert kept.results[0].row.source.quote == old.CIRCLE
    assert result.by_result(kept.results[0].event) == (kept,)
    assert not result.outstanding and result.chain.holding(2, 1)
    from novel.memory.ledger import Account
    from tests.test_ability_memory import TASK

    account = Account(1, "船票", "一", "北港", "张")
    today = long.for_task(svc, task, query, day=TASK.day, accounts=(account,))
    assert today.balances[account].available is None
    assert today.journey(1, 2) == (None, None, None)
    assert not today.ability(TASK).ready
    with pytest.raises(MaterialError, match="wrong_day"):
        today.ability(replace(TASK, day=TASK.day + 1))
    assert run.replay.resume() == marker
    with pytest.raises(MaterialError, match="wrong_handoff"):
        long.for_task(svc, task, query, day=None, volume=2)

    def changed(c):
        # A local F02 packet whose stamp no longer matches cannot resurrect the promise.
        count = c.execute(
            "UPDATE handoff_turns SET packet=? WHERE book_id=? AND step=1",
            ("0" * 64, snapshot.book_id),
        ).rowcount
        assert count == 1
        long._archive(c, snapshot, 1, result.chain)

    with pytest.raises(MaterialError, match="changed_handoff_reply"):
        run.service.db.write(changed)

    done = old.proceed(opened, closed, result.receipt)
    assert done.actual.last_chapter == 4
    with pytest.raises(MaterialError, match="outside_scope"):
        long.for_task(svc, task, query, day=None, volume=1)


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_K03_next_volume_writer_has_only_the_granted_memory(opened, closed):
    from novel.memory.continuity import long, read
    from novel.memory.voice import Scene

    snapshot, plan = old.fifth(opened, closed)
    run = closed[0]
    db = run.service.db
    chain = db.read(lambda c: read(c, run.store, snapshot))
    sentence = "查清4号船"
    start = old.CIRCLE.index(sentence)
    # The lock has no calendar day. Without explicit bounds and an acquisition day it stays hidden.
    assert chain.frames[-1].day_at(1) is None
    day = 20
    granted = h.Visible((4, 1), None, None, start, start + len(sentence))
    view = h.View(snapshot, plan.task, "P08", 4, 1, day, (granted,), address="沈禾")
    svc = h.Search(db, run.store, lambda *_: view)
    query = h.Query(sentence)
    assert not long.for_task(svc, plan.task, query, day=day).passages
    # Now the task owner supplies a dated, approved interval for this actor only.
    view = replace(view, allowed=(replace(granted, day=10, learned=20),))
    visible = long.for_task(svc, plan.task, query, day=day, scene=Scene(1, 3, 3, "渡口"))
    assert [q.quote for q in visible.passages] == [sentence] and not hasattr(visible, "promises")
    assert all(old.PROMISE not in x.text for x in visible.voice.blocks())
    with pytest.raises(MaterialError, match="outside_scope"):
        long.for_task(svc, plan.task, query, day=day, volume=1)
    view = replace(view, viewpoint=999, address="陌生人")
    with pytest.raises(MaterialError, match="unknown_viewpoint"):
        long.for_task(svc, plan.task, query, day=day)


def test_case_K03_relay_remembers_original_but_cannot_prove_the_message(tmp_path):
    from novel.memory.continuity import long
    from tests.test_knowledge_memory import FULL, NAMES, archive, speech

    rows = [speech(1, 1, FULL, {2: FULL})]
    for n in (2, 3, 4):
        rows.append(speech(n, n, FULL, {n + 1: FULL}, f"转述{NAMES[n - 2]}"))
    trace = archive(tmp_path, rows)
    claim = long.message(trace, FULL, 5, day=4)
    assert claim.received.evidence == (4,) and claim.truth.status == "依据不足"
    assert claim.paths == ((4, 3, 2, 1),)
    assert not long.message(trace, FULL, 5, day=3).received.evidence


def test_case_K03_change_site_rechecks_only_its_own_grants(tmp_path):
    from novel.memory.continuity import long
    from tests.test_authority_memory import grant, histories, query, rule

    projection = histories(tmp_path, rule(), grant(), grant("沈禾", "许川", site="南港、北港"))
    south = query(site="南港")
    north = query(site="北港")
    scopes = long.permissions(projection, (south, north), day=3)
    assert scopes[south].allowed and set(scopes[south].events) == {1, 2, 3}
    assert not scopes[north].allowed
    assert long.permissions(projection, (south,), day=3)[south] == scopes[south]


def test_case_K03_revisit_needs_a_changed_choice_and_new_grant(env):
    from novel.memory.continuity import long
    from tests.test_learning_question import GO, ask, owner

    desk, original, script, permits = env
    token = permits[0]
    assert ask(desk, original, script, GO) == GO
    updated = replace(
        original,
        basis=(replace(original.basis[0], text="原持有人已卸任。"),),
        stage="关键章",
        changed=True,
        revisit=True,
    )
    assert long.revisit(desk, original, token, updated, None, 8) is None
    permits[0] = replace(token, token="c" * 64)
    assert long.revisit(desk, original, token, replace(updated, mutable=False), None, 8) is None
    assert (
        long.revisit(desk, original, token, replace(updated, basis=original.basis), None, 8) is None
    )
    moved = replace(original.basis[0], source=updated.choice.source)
    assert long.revisit(desk, original, token, replace(updated, basis=(moved,)), None, 8) is None
    script.frames.append(("L04", GO))
    assert long.revisit(desk, original, token, updated, owner(desk), 8) == 8
    assert desk.decide(updated) == GO
    assert [r["locator"]["card"] for r in script.calls] == ["L04", "L04"]
