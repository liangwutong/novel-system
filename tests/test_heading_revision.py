"""E06. A terminal correction invalidates the heading but never erases its disclosure."""

from pathlib import Path

import pytest

from novel.core.runtime import Phase
from novel.gateway.dispatch import Gateway
from tests import test_active_unit_closing as closing
from tests.test_active_unit_closing import commission as commission
from tests.test_active_unit_closing import comparison_for as comparison_for
from tests.test_active_unit_closing import fixture as fixture
from tests.test_active_unit_closing import unit as unit

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    "unit",
    [dict(volume=closing._rule("拟题", ""), chapter=closing._rule("拟题", ""))],
    indirect=True,
)
@pytest.mark.parametrize("interruption", ["handoff", "refusal", "retry"])
def test_case_E06_heading_after_terminal_repair_keeps_every_writer_disclosure(
    unit, monkeypatch, interruption
):
    tape, run, meter, book, plan = unit
    corrected = "沈禾把原账册递到许川手里，许川当面接过。"
    sent, reviews = [], []
    dispatch = Gateway._send

    def observe(self, job, lease, packet, prior):
        key = job.schema.key
        if job.purpose != "probe":
            if key.card == "W01" and key.mode == "main":
                assert tuple(b.reason for b in job.blocks[6:] if b.reason) == tuple(sent)
                reviews.append(job.review_items[0][0].schema.key.card)
            elif key.card in ("V05", "W04", "V04"):
                sent.append(packet.frozen.fingerprint)
                if key.card == "V04":
                    assert "岸边的芦苇" not in packet.compiled.user
                if key.card == "V05":
                    assert corrected not in packet.compiled.user
        return dispatch(self, job, lease, packet, prior)

    monkeypatch.setattr(Gateway, "_send", observe)
    closing._expect_title(tape, "volume", "拟题", "两岸")
    assert run("D10")["stage"] == "D10"
    closing._title_chapter(tape, plan)
    assert run("D12")["terminal"]
    closing._title_prose(tape)
    closing._expect_title(tape, "chapter", "拟题", "芦苇", "两岸")
    tape.expect("F04", "main", "revision", closing.flow.DONE)
    retry = interruption != "handoff"
    if retry:
        tape.expect("W01", "main", closing.public.PASS, "岸边的芦苇", closing.flow.DONE)
        tape.expect("V04", "main", closing.flow.DONE)
    tape.expect("W01", "main", closing.public.PASS, "岸边的芦苇", closing.flow.DONE)
    tape.expect("V04", "main", corrected, closing.flow.DONE)
    tape.expect("V01", "main", closing.flow.pickup.answer(closing.flow.item(corrected)))
    tape.expect("V02", "independent", None)
    tape.expect("V02", "compare", None)
    closing._expect_title(tape, "chapter", "拟题", "水声", "两岸")
    tape.expect("F04", "main", "passed", corrected)
    tape.expect("F05", "main", None, corrected, "两岸", "水声")

    def lost(event):
        if (
            event.phase == Phase.AFTER_COMMIT
            and event.key.operation
            == ("candidate_refusal" if interruption == "refusal" else "candidate_handoff")
            and tape.calls[-1] == ("V04", "main")
        ):
            raise InterruptedError("lost_repair_ack")

    with monkeypatch.context() as fault:
        fault.setattr(tape.runtime.clock, "pause", lost)
        with pytest.raises(InterruptedError, match="lost_repair_ack"):
            run("E12")
    assert tape.queue[0][0] == ("W01" if interruption == "refusal" else "V01", "main")
    result = run("E12")
    assert result["locked"] == 1 and result["terminal"] and not tape.queue
    assert reviews == ["V05", "W04", "V05"] + ["V04"] * (1 + retry) + ["V05"]
    assert len(sent) == len(set(sent)) == len(reviews)
    path = Path(result["directory"])
    assert (path / "目录.txt").read_text() == "两岸\n  水声\n"
    assert (path / "正文.txt").read_text() == f"两岸\n\n水声\n\n{corrected}\n"
    balance = meter.ledger.balance(book)
    assert not balance.held and run("E12") == result and meter.ledger.balance(book) == balance
