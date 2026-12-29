"""Reopen an actual unit at V01 and require independent L07 evidence before any lock."""

import pytest

from novel.book import STORY_UNIT
from novel.core.runtime import Phase
from novel.planning import chapter
from novel.verify import overlap
from novel.workflow import graph
from ops import story_serial
from tests import test_candidate_extract as changes
from tests import test_candidate_overlap as example
from tests import test_release as public
from tests.integration.test_md import approvals
from tests.test_active_intake import commission as commission
from tests.test_active_library import native_tapes as native_tapes
from tests.test_active_unit_closing import unit as unit
from tests.test_candidate_overlap import library as library
from tests.test_library_fingerprint import fixture as fixture
from tests.test_plan_comparison import comparison_for as comparison_for

pytestmark = pytest.mark.offline


@pytest.fixture
def approved(unit, commission, monkeypatch):
    tape, run, meter, book = unit
    cfg = commission[0]
    # Simulate a writer producing a line that also occurs in a separate synthetic work.
    text = example.OUTSIDE[0]
    tape.expect("P08", "main", public.TASK)
    tape.expect("W01", "main", public.PASS)
    tape.expect("W04", "main", text, STORY_UNIT)
    change = example.event(1, text)
    change.update(主体="齐山", 对象="三枚旧铜钱")
    change["附项"].update(动作="封进", 地点="未说明")
    tape.expect("V01", "main", changes.answer(change))

    def stop(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "candidate_extract":
            raise InterruptedError("extracted")

    with monkeypatch.context() as fault:
        fault.setattr(tape.runtime.clock, "pause", stop)
        with pytest.raises(InterruptedError, match="extracted"):
            run("E12")
    assert not tape.queue
    assert tape.calls[-4:] == [("P08", "main"), ("W01", "main"), ("W04", "main"), ("V01", "main")]
    assert tape.calls.count(("W04", "main")) == 1
    with story_serial._book(cfg, meter, False, book, True) as (service, store, original, _):
        head = original[2]
        assert head.last_chapter == 0
        plan = service.db.read(lambda c: chapter.results(c, head))
        assert plan.permit is not None
        service.db.read(lambda c: approvals(c, tape.comparison.sources[0].ref.stamp))
        yield None, (cfg, service, store, None), head, plan


def test_case_MD_active_candidate_case_E04_active_unlocked_overlap(approved, library):
    _, (_, svc, _, _), head, _ = approved
    library.verdict = "局部重写"
    worker = example.run(overlap, approved, library)
    library.send = False
    waiting = worker.run()
    assert waiting.pending and not worker.confirm(waiting) and not library.replay.calls
    library.send = True
    report = worker.run()
    assert not report.passed and report.status == "rewrite" and not worker.confirm(report)
    assert worker.confirm_revision(report) and len(library.replay.calls) == 1
    ((role, mode), message) = library.replay.calls[0]
    assert (role, mode) == ("L07", "main")
    assert example.OUTSIDE[0] in message and all(s not in message for s in example.OUTSIDE[1:])
    (outcome,) = report.external.outcomes
    assert outcome.local[0].quote == outcome.external[0].quote == example.OUTSIDE[0]
    assert example.OUTSIDE[0] not in report.actions[0].public
    assert example.run(overlap, approved, library).run().digest == report.digest
    assert len(library.replay.calls) == 1
    library.ledger.revoke(library.grant)
    assert not worker.confirm_revision(report) and len(library.replay.calls) == 1
    assert svc.db.read(lambda c: graph.head(c, svc.book)) == head
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
