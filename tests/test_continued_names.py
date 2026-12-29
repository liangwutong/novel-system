"""A name seen in the chapter seam never authorizes the old holder's proposition."""

from dataclasses import replace

import pytest

from novel.planning import chapter
from novel.planning.chapter import continuation
from novel.writing.release.projection import Assignment, project
from tests.test_continue_runner import approved as approved
from tests.test_continue_runner import assigned as assigned
from tests.test_continue_runner import base as base
from tests.test_continue_runner import comparison_for as comparison_for
from tests.test_continue_runner import first_lock as first_lock
from tests.test_continue_runner import fixture as fixture
from tests.test_continue_runner import library as library
from tests.test_continue_runner import opened as opened
from tests.test_continue_runner import ordinary_first as ordinary_first
from tests.test_continue_runner import planned as planned
from tests.test_continue_runner import ready as ready
from tests.test_continue_runner import released as released
from tests.test_continue_runner import source as source
from tests.test_continue_runner import story

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


def test_case_D13_seam_spellings_alone_no_stale_holding(first_lock, opened, library, monkeypatch):
    run, script = story(opened, first_lock, library)
    _, p07, _ = next(x for x in script.queue if x[0] == ("P07", "main"))
    p07["必要结果及依据"][0]["依据"] = ["A1"]
    p07["场次与候选材料编号"][0]["候选材料号"] = ["Z1", "A1"]
    s = run._plan(first_lock).actual
    db = run.service.db
    plan = db.read(lambda c: chapter.results(c, s))

    def publish():
        return db.read(lambda c: project(c, run.store, s, plan))

    from novel.memory import continuity

    chain = db.read(lambda c: continuity.read(c, run.store, s))
    assert any(
        p.role == "对象" and p.entity == 2 and p.name == "原账册"
        for e in chain.projection.events
        for p in e.parties
    )
    result = publish()
    assert result.viewpoint == "沈禾" and result.start == "查清1号船"
    text = "".join(b.text for b in (*result.blocks, *result.writer_blocks))
    assert "沈禾" in text and "原账册" in text
    for forbidden in ("沈禾持有原账册", "原账册为原件", "船主等着结账", "已靠过岸"):
        assert forbidden not in text
    task = script.queue[0][1]["给主笔的任务"]
    assert result.accept(Assignment(给主笔的任务=task))
    assert not result.accept(Assignment(给主笔的任务=task + "沈禾持有原账册。"))
    assert not result.accept(Assignment(给主笔的任务=task + "原账册为原件。"))
    cue = db.read(lambda c: continuation.read(c, run.store, s, first_lock.receipt_id))
    assert dict(cue.spellings) == {"实体1": "沈禾", "实体2": "原账册"}
    event = chain.projection.events[0]
    unbound = replace(
        event,
        parties=tuple(replace(p, entity=None) if p.role == "对象" else p for p in event.parties),
    )
    uncertain = replace(chain, projection=replace(chain.projection, events=[unbound]))
    incomplete = db.read(
        lambda c: continuation.read(c, run.store, s, first_lock.receipt_id, chain=uncertain)
    )
    assert incomplete.spellings == (("实体1", "沈禾"),)
    assert not incomplete.direct and not incomplete.proved
    assert incomplete.witness is None and incomplete.event_id is None
    for bad, code in (
        (replace(cue, viewpoint="实体2"), "wrong_chapter_start"),
        (replace(cue, spellings=cue.spellings + (("实体3", "沈禾"),)), "unresolved_address"),
        (incomplete, "unresolved_address"),
    ):
        monkeypatch.setattr(continuation, "read", lambda *_a, bad=bad, **_k: bad)
        with pytest.raises(ValueError, match=code):
            publish()


def test_case_D13_authorized_continuous_seam_rechecks_on_dispatch(first_lock, opened, library):
    from novel.memory import continuity
    from novel.memory.search import View, Visible
    from novel.writing.release import Release

    run, script = story(opened, first_lock, library)
    snap = run._plan(first_lock).actual
    db = run.service.db
    plan = db.read(lambda c: chapter.results(c, snap))
    chain = db.read(lambda c: continuity.read(c, run.store, snap))
    day = chain.last.day_at(1) or 1
    line = chain.tail[-1].quote
    offset = line.index("查清1号船")
    scope = View(snap, plan.task, "P08", 1, 1, day, (Visible((1, 1), day, day, offset),))

    def visible(c, root):
        assert root["task_id"] == plan.task
        return scope

    release = Release(
        run.gateway, run.store, run.receivers, snap, moment=day, seam_authority=visible
    )
    release.execute()
    release.execute()
    draft = release.draft()
    seam = draft.job.blocks[-1]
    assert seam.slot == "接缝" and seam.text == line[offset:]
    assert seam.source.quote == seam.text and seam.trim == "keep"
    assert draft.scene.start == "查清1号船"
    assert [k for (k, _), msg, _ in script.calls if seam.text in msg][-2:] == ["P08", "W01"]
    packet = run.gateway.prepare(draft.job)
    assert packet.compiled.user.count(seam.text) == 1
    assert line not in packet.compiled.user
    scope = None
    with pytest.raises(ValueError, match="missing_visible_seam"):
        release.draft()
