"""E11. Dispatch F05, reread when needed and atomically release one edition to export."""

import pytest

from novel.core.rights import Receiver
from tests import test_candidate_extract as pickup
from tests.test_delivery_check import answer, inspect
from tests.test_delivery_check import locked as locked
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


def checker(locked, client=None):
    from novel.delivery.check import FinalCheck

    gate, receipt = locked
    return FinalCheck(
        client or gate.release.gateway,
        Receiver("F05", "deepseek", "cn", 0, False, False),
        gate.comparison,
        receipt.actual,
    )


def send(locked, approved, mode="satisfied"):
    run = checker(locked)
    assert run.schedule() == "F05" and run.schedule() == "F05"
    job = run.job()
    assert job.schema.key.card == "F05" and not job.tools and not job.external
    assert tuple(dict.fromkeys(b.slot for b in job.blocks)) == (
        "要求原话",
        "候选清单",
        "章序",
        "题名",
        "定稿",
        "公开与覆盖",
    )
    frozen = run.gateway.prepare(job)
    assert (
        "沈禾须亲手" in frozen.compiled.user
        and "许川从沈禾手里接过原账册。" in frozen.compiled.user
    )
    doc = inspect(*locked)
    value = answer(doc)
    first = value["逐项"][0]
    if mode == "breach":
        first.update(判定="已确认违反", 理由="未及时交付。")
    elif mode == "evidence":
        first.update(判定="待核实", 待补动作=["复核交付结果"], 章段和引句=[])
    replay, client = pickup.transport(approved[1], job.step, frozen.frozen, value)
    assert checker(locked, client).execute() == mode
    replay.finish()


@pytest.fixture
def frozen_book(locked, approved):
    send(locked, approved)
    return locked, checker(locked).freeze()


def test_case_E11_one_freeze_across_restart(frozen_book, library):
    (gate, receipt), edition = frozen_book
    run = checker((gate, receipt))
    assert edition.candidate.digest == inspect(gate, receipt).digest
    assert edition.receipt.operation == "freeze" and len(edition.receipt.successors) == 1
    assert run.schedule() == "frozen"
    library.outage = True
    assert run.freeze() == edition
    assert (
        gate.db.read(lambda c: c.execute("SELECT count(*) FROM delivery_freezes").fetchone()[0])
        == 1
    )
    gate.db.write(lambda c: c.execute("UPDATE delivery_reads SET manifest='{}'").rowcount)
    with pytest.raises(ValueError):
        run.freeze()


def test_case_E11_violation_retains_frozen_chapter_only(locked, approved):
    send(locked, approved, "breach")
    run = checker(locked)
    assert run.schedule() == "breach" and run.decision().逐项[0].章段和引句
    with pytest.raises(ValueError):
        run.freeze()
    assert inspect(*locked).frames[0].terminal


def test_case_E11_missing_link_reread_and_comparison_outage(locked, approved, library):
    gate, receipt = locked
    gate.db.write(lambda c: c.execute("DELETE FROM chapter_duty_events").rowcount)
    run = checker(locked)
    send(locked, approved, "evidence")
    assert run.schedule() == "evidence"
    with pytest.raises(ValueError):
        run.freeze()
    run.reread()
    send(locked, approved)
    library.outage = True
    with pytest.raises(ValueError):
        run.freeze()
    library.outage = False
    assert run.freeze().candidate.snapshot == receipt.actual
