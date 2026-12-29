"""Named unit boundaries and distinction between last volume and last chapter."""

from types import SimpleNamespace

import pytest

from ops import story_planning as planning
from ops import story_serial as serial
from tests.test_active_intake import commission as commission

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("permit", [None, "issued"])
def test_case_D12_unit_status_needs_permission_in_last_volume(monkeypatch, permit):
    head = SimpleNamespace(book_id="unit", last_chapter=0, memory=1, plan=3)
    adopted = SimpleNamespace(
        chapter=1, task=9, permit=permit, pending=(), position=SimpleNamespace(ending=True)
    )
    whole = SimpleNamespace(layout=SimpleNamespace(ends=(8,)), receipt=3)
    volume = SimpleNamespace(index=1, receipt=4)
    monkeypatch.setattr(planning.book, "results", lambda *_: whole)
    monkeypatch.setattr(planning.volume, "results", lambda *_: volume)
    monkeypatch.setattr(planning.chapter, "results", lambda *_: adopted)
    monkeypatch.setattr(
        planning.graph, "current", lambda *_: {"acceptance": "P08", "state": "ready"}
    )
    status = planning._status(None, head)
    assert status["volumes"] == 1 and status["next_role"] == "P08"
    assert status["terminal"] is (permit is not None)


def test_case_E12_unit_dispatch_cannot_close_long_story(commission):
    cfg, runtime, submit = commission
    book = submit()["book_id"]
    meter = SimpleNamespace(ledger=SimpleNamespace(runtime=runtime))
    for opts, message in [
        ({"single": True}, "named_unit_required"),
        ({"book_id": book}, "named_unit_required"),
        ({"book_id": book, "prefix_target": 10}, "wrong_prefix_scope"),
        ({"book_id": book, "chapter": 1}, "wrong_chapter_scope"),
    ]:
        with pytest.raises(PermissionError, match=message):
            serial.run(
                cfg,
                meter,
                through="E12",
                send=True,
                replay=pytest.fail,
                bind_study=pytest.fail,
                **opts,
            )
