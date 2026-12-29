"""K02. The closing plan is relative to the last lock, not the projected end of volume 1."""

import pytest

from tests import test_next_volume as stage
from tests import test_planning_ending as finish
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

pytestmark = [
    pytest.mark.offline,
    pytest.mark.parametrize("opened", ["later"], indirect=True),
    pytest.mark.usefixtures("released"),
]


def close_next(opened, closed):
    from novel.planning import ending

    run, source, state = closed
    receipt = stage.transition(closed)
    done = stage.proceed(opened, closed, receipt.receipt_id)
    position = run.service.db.read(lambda c: opened[0].next_chapter(c, done.actual, 5))
    end = ending, source, run.gateway, done.actual, position
    proposal = finish.propose()
    proposal["必要结果"][0].update(最早章=5, 最晚章=5)
    job = ending.Closing(run.gateway, run.store, finish.ROLES)
    assert job.schedule() == (1,)
    prompt = run.gateway.prepare(job.job(1)).compiled.user
    assert stage.CIRCLE in prompt and state.receipt.receipt_id == position.start_receipt
    assert finish.send(end, proposal).status() == "review"
    assert finish.send(end, finish.review()).status() == "P07"
    return done.actual, position


def test_case_K02_closing_requires_four_real_locks_and_the_fifth_chapter(opened, closed):
    from dataclasses import replace

    from novel.planning import ending

    db = closed[0].service.db
    s, p = close_next(opened, closed)
    assert db.read(lambda c: ending.approval(c, s, p)).chapter == 5
    with pytest.raises(ValueError):
        db.read(lambda c: ending.approval(c, s, replace(p, start_receipt="0")))
