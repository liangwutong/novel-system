"""N12. A proposal or a generic V02 pass cannot settle a non-final volume."""

from dataclasses import replace

import pytest

from novel.commit.preflight import Preflight
from novel.commit.preflight.volume import _bans
from novel.core.material import MaterialError
from novel.memory import continuity
from novel.planning.book.protocol import Landing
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
from tests.test_volume_boundary import runner, story
from tests.test_volume_boundary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
]


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_missing_last_result_never_locks_on_forecast(first_lock, opened, library):
    run, script = story(opened, first_lock, library)
    key, _, materials = script.queue[-2]
    assert key == ("V01", "main")
    script.queue[-2] = key, runner.flow.pickup.answer(), materials
    with pytest.raises(MaterialError, match="unproved_volume_result"):
        run.run(through=4, boundary=True)
    assert not script.queue
    assert run.replay.resume().snapshot.last_chapter == 3
    assert not run.service.db.read(
        lambda c: c.execute("SELECT 1 FROM tasks WHERE acceptance='F02'").fetchone()
    )


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_N12_earlier_preparation_receipt_and_real_result_required(
    first_lock, opened, library, monkeypatch
):
    run, script = story(opened, first_lock, library)
    run.run(through=3)
    prepare, read = Preflight.prepare, continuity.read
    seen = []

    def missing(*a, **kw):
        previous = read(*a, **kw)
        assert [(d.chapter, d.status) for d in previous.duties] == [(2, "preparation")]
        seen.append(previous.receipt)
        return replace(previous, duties=())

    def no_event(*a, **kw):
        previous = read(*a, **kw)
        events = [e for e in previous.projection.events if e.chapter != 2]
        return replace(previous, projection=replace(previous.projection, events=events))

    def recheck(gate, request):
        with monkeypatch.context() as temporary:
            temporary.setattr(continuity, "read", missing)
            with pytest.raises(MaterialError, match="missed_preparation"):
                prepare(gate, request)
            temporary.setattr(continuity, "read", no_event)
            with pytest.raises(MaterialError, match="unproved_volume_result"):
                prepare(gate, request)
        return prepare(gate, request)

    monkeypatch.setattr(Preflight, "prepare", recheck)
    run.run(through=4, boundary=True)
    state = run.replay.resume()
    assert seen and not script.queue and state.snapshot.last_chapter == 4
    assert not state.frames[-1].request.payload["proof"]["actual"]


def test_case_N12_ban_requires_each_applicable_chapter():
    ban = Landing(
        要求号=3,
        原句="第二章至第五章不可交付。",
        行动="无",
        结果项=0,
        起章=2,
        止章=5,
        准备章位=[],
        公开范围="未说明",
    )
    receipts = {(n, 3, "ban_checked"): () for n in (2, 3)}
    _bans((ban,), 1, 4, receipts, (3,))
    _bans((ban,), 5, 7, {(5, 3, "ban_checked"): ()}, ())
    with pytest.raises(MaterialError, match="unchecked_ban"):
        _bans((ban,), 1, 4, receipts, ())
    with pytest.raises(MaterialError, match="unchecked_ban"):
        _bans((ban,), 1, 4, {(2, 3, "ban_checked"): ()}, (3,))
