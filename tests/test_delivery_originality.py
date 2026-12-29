"""E11. Reopen locked chapters and rescan all book sources before delivery."""

from dataclasses import replace

import pytest

from novel.commit.publish import Publisher
from novel.library.review.rights import withdraw
from tests import test_candidate_overlap as chapter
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
from tests.test_review_flow import DONE

pytestmark = pytest.mark.offline


@pytest.fixture
def locked(terminal_case):
    from novel.delivery.check.manifest import read

    gate, req = terminal_case
    receipt = Publisher(gate).submit(req)
    catalog = gate.db.read(lambda c: read(c, gate.store, receipt.actual))
    return catalog, gate.comparison


def test_case_E11_rechecks_actual_locked_text_and_current_sources(locked, library):
    from novel.delivery.check.originality import compare

    catalog, probe = locked
    library.calls.clear()
    proof = compare(catalog, probe)
    assert len(proof.digest) == 64 and probe.db.read(proof.confirm)
    assert len(library.calls) == 2 and not library.replay.calls
    assert proof.summary["catalog"] == catalog.digest
    assert DONE not in str(proof.summary) and chapter.OUTSIDE[0] not in str(proof.summary)
    library.outage = True
    assert probe.db.write(proof.fence)
    assert not probe.db.read(proof.confirm)
    with pytest.raises(ValueError):
        compare(catalog, probe)
    library.outage = False
    assert compare(catalog, probe).digest == proof.digest
    src = library.source
    probe.receipts = (src.readings[1],)
    assert not probe.db.write(proof.fence)
    assert not probe.db.read(proof.confirm)
    # A live grant on a different interval of the same edition does not cover this reading.
    probe.sources = (
        replace(
            src,
            selection=src.readings[0].selections[0],
            steps=src.steps[:1],
            readings=src.readings[:1],
        ),
    )
    with pytest.raises(ValueError):
        compare(catalog, probe)
    probe.sources = (src,)
    assert compare(catalog, probe).digest != proof.digest
    probe.sources = ()
    assert not probe.db.read(proof.confirm)
    with pytest.raises(ValueError):
        compare(catalog, probe)


@pytest.mark.parametrize("decision", ["clear", "denied", "more"])
def test_case_E11_book_adjudication_is_locked_and_replayable(locked, library, decision):
    from novel.delivery.check.originality import compare

    catalog, probe = locked
    # A controlled one-character name forces C05 to report a pair only in the delivery scan.
    probe.names = ("接",)
    factory = library.checks.review

    def joint(issue, windows):
        assert issue.mode == "book" and issue.locked and not issue.editable
        # Adapt only the fixture that writes the canned response. Real C07 receives issue unchanged.
        worker = factory(replace(issue, editable=issue.locked), windows)
        if not library.replay.calls:
            _, frame = library.replay.frames[0]
            if decision == "denied":
                frame["结论"] = "局部重写"
            library.replay.frames = [("book", frame)]
            if decision == "more":
                gap = dict(一侧="原作", 材料号=1, 首段=1, 末段=1)
                more = dict(材料号=2, 段号=1, 原句=chapter.OUTSIDE[0], 扩引="")
                library.replay.frames = [
                    ("book", dict(frame, 结论="补证", 缺口=[gap])),
                    ("book", dict(frame, 原作依据=frame["原作依据"] + [more])),
                ]
        return worker

    library.checks.review = joint
    if decision == "denied":
        with pytest.raises(ValueError):
            compare(catalog, probe)
    else:
        proof = compare(catalog, probe)
        assert probe.db.read(proof.confirm)
        assert compare(catalog, probe).digest == proof.digest
        withdraw(probe.db, probe.book, library.grant.fingerprint)
        assert not probe.db.write(proof.fence)
        assert not probe.db.read(proof.confirm)
    assert [mode for mode, _ in library.replay.calls] == ["book"] * (2 if decision == "more" else 1)
