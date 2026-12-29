"""D05. Keep enrolled packets stable and avoid asking for private notes twice."""

import pytest

from novel.book import intent
from tests.test_active_commission import chain as chain
from tests.test_active_intake import commission as commission
from tests.test_active_intent import FUTURE, direction, interpret
from tests.test_active_intent import batches as batches
from tests.test_active_intent import verified as verified
from tests.test_commission_intent import PUBLIC, SECRET

pytestmark = pytest.mark.offline


def test_case_D05_enrolled_reading_retains_original_instructions(verified, monkeypatch):
    _, reopen, queue, seen = verified
    with reopen() as (_, story, _, check):
        worker = interpret(story, check.store)
        # Enroll a pre-brief scope without changing the active model route or gateway.
        with monkeypatch.context() as old:
            old.setattr(intent, "archived", lambda: True)
            (step,) = worker.schedule()
        frozen = story.gateway.prepare(worker.job(step)).frozen

    queue.append(("I04", direction()))
    with reopen() as (_, story, _, check):
        worker = interpret(story, check.store)
        assert worker.schedule() == (step,)
        assert story.gateway.prepare(worker.job(step)).frozen.fingerprint == frozen.fingerprint
        receipt = worker.execute(step)
        assert worker.execute(step) == receipt and not queue
        assert "每项都要写具体失效条件" not in seen[-1][1]


def test_case_D05_brief_public_retry_preserves_private_evidence(verified):
    book, reopen, queue, seen = verified
    bad = direction()
    bad["可见短版"][0]["短句"] = SECRET
    patch = {key: [] for key in bad}
    patch["可见短版"] = direction()["可见短版"]
    queue.extend([("I04", bad), ("I04", patch)])
    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        worker.execute(*worker.schedule())
        message = seen[-1][1]
        assert all(
            s in message
            for s in (PUBLIC, SECRET, FUTURE, "每项都要写具体失效条件", "只填一个核准编号")
        )
        assert not db.read(lambda c: c.execute("SELECT 1 FROM intent_short").fetchone())
        (step,) = worker.schedule()

    with reopen() as (db, story, _, check):
        worker = interpret(story, check.store)
        assert worker.schedule() == (step,)
        receipt = worker.execute(step)
        assert worker.execute(step) == receipt and not queue
        assert "三个私有列表均交空数组" in seen[-1][1]
        notes = db.read(lambda c: intent.results(c, book)).items
        assert any(i.note.解释 == SECRET and i.evidence and i.recipient == "P01" for i in notes)
        assert db.read(lambda c: intent.public(c, book)) == (intent.Public(1, PUBLIC, "偏好"),)
        assert not db.read(lambda c: intent.public(c, book, recipient="W04"))
