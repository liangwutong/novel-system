"""E10. A published chapter remains readable while the index trails the story."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.storage.commit import Conflict, deliver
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


def test_case_E10_latest_receipt_snapshot_and_index_task(terminal_case):
    from novel.memory.replay import Replay, frames

    run, req = terminal_case
    api = Replay(run.service, run.store)
    before = api.resume()
    assert before.stage == "lock" and before.task == req.task_id and not before.frames
    assert api.lookup(req) is None
    receipt = Publisher(run).submit(req)
    state = api.resume()
    assert state.receipt == receipt and state.snapshot == receipt.actual
    assert state.task == receipt.successors[0] and state.stage == "F05"
    assert api.lookup(req) == receipt and state.frames == api.resume().frames
    with pytest.raises(Conflict, match="changed_input"):
        api.lookup(replace(req, payload=dict(req.payload, parent_receipt="0")))
    (frame,) = state.frames
    assert frame.terminal and frame.chapter == 1 and frame.receipt == receipt.receipt_id
    assert frame.title == "第1章" and frame.volume_title == "第1卷" and frame.volume == 1
    assert frame.rows[0][2].source.quote == run.report.candidate.text
    for snapshot, cut in ((req.expected, None), (state.snapshot, 0)):
        assert run.db.read(lambda c, s=snapshot, n=cut: frames(c, run.store, s, through=n)) == ()
    with pytest.raises(ValueError):
        run.db.read(lambda c: frames(c, run.store, req.expected, through=1))
    with pytest.raises(ValueError):
        run.db.read(lambda c: frames(c, run.store, replace(state.snapshot, memory=1)))
    jobs = [j for j in state.pending if j.receipt_id == receipt.receipt_id]
    assert len(jobs) == 1 and jobs[0].kind == "chapter_index"
    calls = []

    class Receiver:
        def lookup(self, job):
            return None

        def apply_once(self, job):
            calls.append(job)
            return "收到"

    for _ in range(2):
        assert deliver(run.db, jobs[0].id, Receiver()) == "收到"
    assert calls == jobs and jobs[0] not in api.resume().pending
    assert api.resume().receipt == receipt


def test_case_E10_detect_disconnected_title_and_event_proof(terminal_case):
    from novel.memory.replay import Replay

    run, req = terminal_case
    Publisher(run).submit(req)
    api = Replay(run.service, run.store)
    run.db.write(
        lambda c: (
            c.execute("UPDATE title_approvals SET title='别的标题' WHERE kind='chapter'").rowcount
        )
    )
    with pytest.raises(ValueError):
        api.resume()
    run.db.write(
        lambda c: (
            c.execute("UPDATE title_approvals SET title='第1章' WHERE kind='chapter'").rowcount
        )
    )
    assert api.resume().stage == "F05"
    run.db.write(lambda c: c.execute("DELETE FROM chapter_event_spans WHERE role='quote'").rowcount)
    with pytest.raises(ValueError):
        api.resume()


def test_case_E10_resume_entry_recovers_lock_or_delivery(approved, terminal_case):
    from novel.bootstrap import intake

    cfg, svc, _, _ = approved[1]
    run, req = terminal_case
    assert intake.status(cfg, run.book)["stage"] == "lock"
    receipt = Publisher(run).submit(req)
    for _ in range(2):
        check = intake.resume(cfg, run.book, runtime=svc.runtime)
        assert check["stage"] == "F05" and check["status"] == "ready"
        assert check["last_chapter"] == 1 and check["receipt_id"] == receipt.receipt_id
    run.db.write(lambda c: c.execute("DELETE FROM chapter_event_spans WHERE role='quote'").rowcount)
    with pytest.raises(intake.IntakeError, match="restore_required"):
        intake.resume(cfg, run.book, runtime=svc.runtime)
