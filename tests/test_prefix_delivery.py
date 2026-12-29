"""Locked chapters only. The gateway tape has no reply for extra writing or a finale."""

import json
from types import SimpleNamespace

import pytest

from novel.bootstrap import intake
from novel.core.length import count
from novel.core.runtime import Phase
from novel.delivery.export import bundle
from novel.storage.sqlite import Database
from novel.workflow import graph
from novel.workflow.lease import LeaseService
from tests.continuation_fixtures import line
from tests.test_volume_boundary import LAST, story
from tests.test_volume_boundary import approved as approved
from tests.test_volume_boundary import assigned as assigned
from tests.test_volume_boundary import base as base
from tests.test_volume_boundary import comparison_for as comparison_for
from tests.test_volume_boundary import first_lock as first_lock
from tests.test_volume_boundary import fixture as fixture
from tests.test_volume_boundary import library as library
from tests.test_volume_boundary import opened as opened
from tests.test_volume_boundary import ordinary_first as ordinary_first
from tests.test_volume_boundary import planned as planned
from tests.test_volume_boundary import ready as ready
from tests.test_volume_boundary import released as released
from tests.test_volume_boundary import source as source

pytestmark = pytest.mark.offline


def test_case_E14_reference_observes_length_and_unfinished_tail():
    from novel.delivery.prefix import ready_to_stop

    ongoing = SimpleNamespace(citations=[SimpleNamespace(spans=[SimpleNamespace(paragraph=3)])])
    paragraphs = [SimpleNamespace(number=n, start=0, end=1) for n in (1, 2, 3)]
    paragraphs.append(SimpleNamespace(number=4, start=1, end=1))
    tail = SimpleNamespace(rows=(), version=SimpleNamespace(paragraphs=paragraphs))
    assert not ready_to_stop((3400,) * 54, 200000, tail)
    assert ready_to_stop((3600,) * 55, 200000, tail)
    tail.rows = ((1, "pending", ongoing),)
    assert not ready_to_stop((3600,) * 56, 200000, tail)
    paragraphs[-1].end = 2
    assert not ready_to_stop((3600,) * 56, 200000, tail)


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_stage_checkpoint_resume_and_old_edition(first_lock, opened, library, tmp_path):
    from novel.delivery.prefix import PrefixDelivery

    run, script = story(opened, first_lock, library)
    cfg, svc, store, clock = opened[1][1]
    stage = PrefixDelivery(svc, store)
    target = sum(count(line(i)) for i in (1, 2)) + 10
    with pytest.raises(ValueError, match="invalid_number"):
        stage.run(run, target=True)
    with pytest.raises(ValueError, match="missing_prefix"):
        stage.collect(1)

    clone = tmp_path / "same-head.sqlite3"
    svc.db.backup(clone)

    def interrupt(e):
        if e.phase == Phase.AFTER_COMMIT and e.key.operation == "lock":
            raise RuntimeError("lost_lock")

    clock.pause = interrupt
    with pytest.raises(RuntimeError, match="lost_lock"):
        stage.run(run, target=target)
    calls = tuple(script.calls)
    assert run.replay.resume().snapshot.last_chapter == 2
    assert [key[0] for key, *_ in calls].count("W04") == 1
    with pytest.raises(ValueError, match="changed_target"):
        stage.run(run, target=target + 1)
    clock.pause = lambda _: None
    # The second lock is durable but the stage has not yet decided to stop.
    # A new unbounded E14 entry point must not skip that decision.
    from novel.workflow.continue_book.run import Continuation

    direct = Continuation(
        script.gateway(),
        run.store,
        run.receivers,
        run.comparison,
        policy=run.policy,
        against=run.against,
    )
    with pytest.raises(ValueError, match="not_dispatched"):
        direct.run(through=3, boundary=True)
    assert direct.run(through=2).snapshot.last_chapter == 2 and tuple(script.calls) == calls
    first = stage.run(run)
    state = run.replay.resume()
    assert first.chapter == state.snapshot.last_chapter == 2 and first.words == target - 10
    assert state.stage == "P07"
    assert intake.status(cfg, svc.book)["reason"] == "prefix_review"
    assert tuple(script.calls) == calls and stage.run(run) == first
    assert not state.frames[-1].terminal
    memory = run.replay.project(state.snapshot)
    assert memory.events
    original = (first.directory / "正文.txt").read_bytes()
    assert original == f"第1卷\n\n第1章\n\n{line(1)}\n\n第2章\n\n{line(2)}\n".encode()
    public = json.loads((first.directory / "版本清单.json").read_bytes())
    assert public["status"] == "未完" and public["words"] == first.words
    assert "目标" not in str(public) and "委托" not in str(public)
    with pytest.raises(intake.IntakeError, match="not_published"):
        intake.collect(cfg, svc.book)
    with pytest.raises(ValueError, match="not_dispatched"):
        run.run(through=3, boundary=True)
    assert tuple(script.calls) == calls
    # Two targets, the same book, lock, credentials-free tape, and effective request bytes.
    with Database(clone, subject=svc.db.identity.subject, book_id=svc.book) as copy:
        twin = LeaseService(copy, svc.runtime)
        model, _, gw, snapshot = opened[1]
        setup = opened[0], (model, (cfg, twin, store, clock), gw, snapshot), *opened[2:]
        other, tape = story(setup, first_lock, library)
        result = PrefixDelivery(twin, store).run(other, target=target + 1)
        assert result.version == first.version
        assert tuple(tape.calls) == calls
    with Database(svc.db.path, subject=svc.db.identity.subject, book_id=svc.book) as db:
        restart = PrefixDelivery(LeaseService(db, svc.runtime), store)
        assert restart.collect(2) == first
        for accepted, proceed, version in (
            (False, True, first.version),
            (True, False, first.version),
            (True, True, "0" * 64),
        ):
            with pytest.raises(ValueError, match="confirmation"):
                restart.resume(2, version, accepted=accepted, proceed=proceed)
        resumed = restart.resume(2, first.version, accepted=True, proceed=True)
        assert restart.resume(2, first.version, accepted=True, proceed=True) == resumed
    assert state.snapshot == run.replay.resume().snapshot
    assert run.replay.project(state.snapshot).events == memory.events
    second = stage.run(run, target=first.words + count(line(3)) + count(LAST) + 12)
    end = run.replay.resume()
    assert end.stage == "F02" and end.snapshot.last_chapter == second.chapter == 4
    assert second.words == first.words + count(line(3)) + count(LAST)
    assert first.directory != second.directory and not script.queue
    assert [key[0] for key, *_ in script.calls].count("W04") == 3
    assert first.directory.joinpath("正文.txt").read_bytes() == original
    first.directory.joinpath("正文.txt").write_bytes(b"changed")
    assert stage.collect(2) == first and (first.directory / "正文.txt").read_bytes() == original
    assert stage.collect(4) == second
    assert stage.resume(2, first.version, accepted=True, proceed=True) == resumed
    assert svc.db.read(lambda c: graph.current(c, svc.book, end.task)["state"]) == "blocked"
    stage.resume(4, second.version, accepted=True, proceed=True)
    assert run.run(boundary=True).task == end.task
    assert svc.db.read(lambda c: graph.current(c, svc.book, end.task)["state"]) == "ready"
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM terminal_permits").fetchone())
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM delivery_exports").fetchone())


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E12_prefix_pause_and_publish_loss(first_lock, opened, library, monkeypatch):
    from novel.delivery.prefix import PrefixDelivery

    run, script = story(opened, first_lock, library)
    _, svc, store, clock = opened[1][1]
    stage = PrefixDelivery(svc, store)
    for phase in (Phase.BEFORE_COMMIT, Phase.AFTER_COMMIT):

        def crash(event, at=phase):
            if event.phase == at and event.key.operation == "prefix_pause":
                raise RuntimeError("lost_pause")

        clock.pause = crash
        with pytest.raises(RuntimeError, match="lost_pause"):
            stage.run(run, target=count(line(1)))
    clock.pause = lambda _: None
    with monkeypatch.context() as patch:
        publish = bundle.publish

        def crash_after_files(path, parts):
            publish(path, parts)
            raise RuntimeError("lost_export")

        patch.setattr(bundle, "publish", crash_after_files)
        with pytest.raises(RuntimeError, match="lost_export"):
            stage.run(run)
    task = run.replay.resume().task
    version = svc.db.read(lambda c: graph.current(c, svc.book, task)["resume_when"])
    with pytest.raises(ValueError, match="prefix_not_exported"):
        stage.resume(1, version, accepted=True, proceed=True)
    recovered = PrefixDelivery(svc, store).run(run)
    assert recovered == stage.collect(1) and not script.calls
    assert recovered.directory.joinpath("正文.txt").read_text() == f"第1卷\n\n第1章\n\n{line(1)}\n"
    assert dict(
        svc.db.read(
            lambda c: c.execute(
                "SELECT operation,count(*) FROM receipts WHERE operation LIKE 'prefix_%' GROUP BY operation"
            ).fetchall()
        )
    ) == {"prefix_goal": 1, "prefix_pause": 1, "prefix_export": 1}


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_repeated_open_actions_review_one_more_and_resume_at_handoff(
    first_lock, opened, library
):
    from novel.delivery.prefix import PrefixDelivery, PrefixReview
    from tests.test_candidate_extract import quote

    run, script = story(opened, first_lock, library)
    cfg, svc, store, clock = opened[1][1]
    chapters = iter((line(2), line(3), LAST))
    for (role, _), answer, _ in script.queue:
        if role == "V01":
            answer["未完"] = [
                dict(
                    事项="等船离开",
                    在场者=["沈禾"],
                    已到哪一步="仍在目送",
                    引句=[quote(next(chapters))],
                )
            ]
    target = count(line(1)) + count(line(2)) + 10

    def interrupt(operation, phase):
        def crash(event):
            if event.key.operation == operation and event.phase == phase:
                raise RuntimeError("lost_review")

        clock.pause = crash

    for phase in (Phase.BEFORE_COMMIT, Phase.AFTER_COMMIT):
        interrupt("prefix_check", phase)
        with pytest.raises(RuntimeError, match="lost_review"):
            PrefixDelivery(svc, store).run(run, target=target)
    clock.pause = lambda _: None
    calls = tuple(script.calls)
    waiting = run.replay.resume()
    assert waiting.snapshot.last_chapter == 3
    assert intake.status(cfg, svc.book)["reason"] == "prefix_recheck"
    stage = PrefixDelivery(svc, store)
    hold = stage.run(run)
    assert isinstance(hold, PrefixReview) and hold.chapter == 3 and hold.target == target
    assert stage.run(run) == hold and tuple(script.calls) == calls
    with pytest.raises(ValueError, match="missing_prefix"):
        stage.collect(3)
    with pytest.raises(ValueError, match="not_dispatched"):
        run.run(through=4, boundary=True)
    with pytest.raises(ValueError, match="wrong_review"):
        stage.resolve(3, "f" * 64, decision="extend_one")
    with pytest.raises(ValueError, match="review_decision"):
        stage.resolve(3, hold.version, decision="continue")
    assert not svc.db.read(
        lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='prefix_export'").fetchone()
    )

    interrupt("prefix_extra", Phase.AFTER_COMMIT)
    with pytest.raises(RuntimeError, match="lost_review"):
        stage.resolve(3, hold.version, decision="extend_one")
    clock.pause = lambda _: None
    stage = PrefixDelivery(svc, store)
    approved_once = stage.resolve(3, hold.version, decision="extend_one")
    assert tuple(script.calls) == calls
    assert run.replay.resume().task == waiting.task
    # One more lock may be dispatched only by the stage loop, then reassessed.
    with pytest.raises(ValueError, match="not_dispatched"):
        run.run(through=5, boundary=True)
    assert run.replay.resume().task == waiting.task and tuple(script.calls) == calls
    boundary = stage.run(run)
    assert isinstance(boundary, PrefixReview) and boundary.chapter == 4
    assert not script.queue and [key[0] for key, *_ in script.calls].count("W04") == 3
    assert stage.resolve(3, hold.version, decision="extend_one") == approved_once
    assert stage.run(run) == boundary
    assert run.replay.resume().stage == "F02"
    assert intake.status(cfg, svc.book)["reason"] == "prefix_recheck"

    prefix = stage.resolve(4, boundary.version, decision="deliver")
    assert prefix == stage.run(run) == stage.collect(4)
    assert json.loads((prefix.directory / "版本清单.json").read_bytes())["status"] == "未完"
    assert intake.status(cfg, svc.book)["reason"] == "prefix_review"
    with pytest.raises(ValueError, match="prefix_not_paused"):
        stage.resolve(4, boundary.version, decision="extend_one")
    with pytest.raises(ValueError, match="confirmation_required"):
        stage.resume(4, prefix.version, accepted=True, proceed=False)
    stage.resume(4, prefix.version, accepted=True, proceed=True)
    resumed = stage.run(run, target=prefix.words + 100)
    assert resumed.stage == "F02" and not resumed.frames[-1].terminal
    assert svc.db.read(lambda c: graph.current(c, svc.book, resumed.task)["state"]) == "ready"


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
@pytest.mark.parametrize("after_resume", [True, False])
def test_case_N12_late_target_keeps_the_inflight_chapter(first_lock, opened, library, after_resume):
    from novel.delivery.prefix import PrefixDelivery, latest_prefix

    run, script = story(opened, first_lock, library)
    stage = PrefixDelivery(run.service, run.store)
    previous = first_lock
    total = count(line(1))
    if after_resume:
        prefix = stage.run(run, target=total + 1)
        assert prefix.chapter == 1
        stage.resume(1, prefix.version, accepted=True, proceed=True)
        previous = run.run(through=2, boundary=True).receipt
        total += count(line(2))
    original = latest_prefix(run.service.db, run.service.book)
    run._plan(previous, boundary=True)
    state = run.replay.resume()
    assert state.stage == "P08"
    before = tuple(script.calls)

    def no_dispatch(state):
        pytest.fail("unexpected_session")

    with pytest.raises(ValueError, match="chapter_in_progress"):
        stage.run_scoped(no_dispatch, target=total + 1)
    assert tuple(script.calls) == before
    assert latest_prefix(run.service.db, run.service.book) == original
    next_chapter = state.snapshot.last_chapter + 1
    done = run.run(through=next_chapter, boundary=True)
    assert done.snapshot.last_chapter == next_chapter
    assert [key[0] for key, _, _ in script.calls[len(before) :]].count("P07") == 0
