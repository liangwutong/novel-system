"""Terminal revisions must preserve spent turns and freeze only the rechecked candidate."""

from pathlib import Path

import pytest

from novel.core.runtime import Phase
from tests import test_active_unit_closing as closing
from tests import test_release as public
from tests.test_active_unit_closing import commission as commission
from tests.test_active_unit_closing import comparison_for as comparison_for
from tests.test_active_unit_closing import fixture as fixture
from tests.test_active_unit_closing import unit as unit

pytestmark = pytest.mark.offline

CHANGED = "沈禾把原账册递到许川手里，许川当面接过。"


def _refusal(unit, monkeypatch, replacement):
    tape, run, _, _ = unit
    closing._title_prose(tape)
    original = closing.flow.DONE
    tape.expect("F04", "main", "revision", original)
    for response in (original, replacement):
        tape.expect("W01", "main", public.PASS, original)
        tape.expect("V04", "main", response, original)

    def lost(event):
        if (
            event.phase == Phase.AFTER_COMMIT
            and event.key.operation == "candidate_refusal"
            and tape.calls[-1] == ("V04", "main")
        ):
            raise InterruptedError("lost_refusal")

    with monkeypatch.context() as fault:
        fault.setattr(tape.runtime.clock, "pause", lost)
        with pytest.raises(InterruptedError, match="lost_refusal"):
            run("E12")
    assert tape.queue[0][0] == ("W01", "main")
    assert tape.calls.count(("F04", "main")) == 1


def test_case_E05_active_noop_case_E07_active_exhaustion_cannot_release(unit, monkeypatch):
    tape, run, meter, book = unit
    _refusal(unit, monkeypatch, closing.flow.DONE)
    with pytest.raises(ValueError, match="terminal_revision_exhausted"):
        run("E12")
    balance = meter.ledger.balance(book)
    with pytest.raises(ValueError, match="terminal_revision_exhausted"):
        run("E12")
    assert balance == meter.ledger.balance(book)
    assert tape.calls.count(("F04", "main")) == 1 and ("F05", "main") not in tape.calls
    assert run("E12", send=False)["locked"] == 0
    assert not tape.queue and tape.calls.count(("V04", "main")) == 2
    assert tape.calls.count(("W01", "main")) == 3


def test_case_E05_active_retry_case_E07_recheck_case_E11_freeze_case_ME_reopen(unit, monkeypatch):
    tape, run, meter, book = unit
    _refusal(unit, monkeypatch, CHANGED)
    tape.expect("V01", "main", closing.flow.pickup.answer(closing.flow.item(CHANGED)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    tape.expect("F04", "main", "passed", CHANGED)
    tape.expect("F05", "main", None, CHANGED)

    def lost(event):
        if event.phase == Phase.AFTER_COMMIT and event.key.operation == "freeze":
            raise InterruptedError("lost_freeze")

    with monkeypatch.context() as fault:
        fault.setattr(tape.runtime.clock, "pause", lost)
        with pytest.raises(InterruptedError, match="lost_freeze"):
            run("E12")
    assert not tape.queue and tape.calls.count(("V04", "main")) == 2
    assert tape.calls.count(("W01", "main")) == 3
    assert tape.calls.count(("F04", "main")) == tape.calls.count(("V01", "main")) == 2
    assert tape.calls.count(("F05", "main")) == 1
    paid = meter.ledger.balance(book)
    count = len(tape.calls)
    status = run("E12", send=False)
    assert status["stage"] == "E12_pending" and status["next_role"] == "export"
    assert "version" not in status and "directory" not in status
    result = run("E12")
    assert result["locked"] == 1 and result["terminal"] and result == run("E12")
    assert (Path(result["directory"]) / "正文.txt").read_text() == CHANGED + "\n"
    assert len(tape.calls) == count and meter.ledger.balance(book) == paid
