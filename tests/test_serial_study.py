"""G15. Registered serial dispatch, without a model or a learning workspace."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.planning.comparison import Comparison
from ops import story_chapter, story_serial
from ops.plan_study import PlanStudy
from ops.story_chapter import WriterStudy
from tests.test_active_intake import commission as commission

pytestmark = pytest.mark.offline


@pytest.fixture
def serial(commission, monkeypatch):
    cfg, rt, submit = commission
    book = submit()["book_id"]
    ledger = SimpleNamespace(runtime=rt, balance=lambda _: SimpleNamespace(held=0))
    original = story_serial._originals

    def run(stage, bind, *, send=True, locked=0):
        def opened(*args):
            source, head = original(*args)
            level = {"D09": 0, "D10": 1, "D12": 2}.get(stage, 3)
            return source, replace(head, memory=1, plan=level, last_chapter=locked)

        monkeypatch.setattr(story_serial, "_originals", opened)
        return story_serial.run(
            cfg,
            SimpleNamespace(ledger=ledger),
            book_id=book,
            through=stage,
            chapter=1 if stage == "E14" else None,
            send=send,
            replay=pytest.fail,
            bind_study=bind,
        )

    return book, run


@pytest.mark.parametrize(
    ("stage", "binding"),
    [
        ("D09", PlanStudy),
        ("D10", PlanStudy),
        ("D12", Comparison),
        ("E14", WriterStudy),
        ("N12", WriterStudy),
        ("E14", Comparison),
    ],
)
def test_case_G15_serial_study_reopens_at_current_book(serial, monkeypatch, stage, binding):
    book, run = serial
    opened = []

    def bind(service, store, through):
        assert service.book == store.owner_id == book and through == stage
        checks = Comparison(store, None, (), background=None)
        value = checks if binding is Comparison else binding(None, checks, None, None, None)
        opened.append((service, store, value))
        return value

    def receive(cfg, meter, service, store, origin, *args, send, replay, permit, **options):
        assert replay is pytest.fail and permit is None
        if stage == "N12":
            assert options.pop("target") is None
        if not send or origin[2].last_chapter:
            assert not options and not opened
        else:
            key = "comparison" if binding is Comparison else "study"
            assert opened == [(service, store, options[key])] and len(options) == 1
        return {"stage": stage}

    if stage in story_serial.PLAN_STAGES:
        monkeypatch.setattr(story_serial, "resume", receive)
    else:
        monkeypatch.setattr(story_chapter, "run_prefix" if stage == "N12" else "resume", receive)
    assert run(stage, bind, send=False)["book"] == book
    if stage == "E14":
        assert run(stage, bind, locked=1)["book"] == book
    assert run(stage, bind)["stage"] == stage and len(opened) == 1


def test_case_G15_serial_study_rejects_cross_binding_before_assembly(serial, monkeypatch):
    _, run = serial
    monkeypatch.setattr("ops.story_planning.assemble", pytest.fail)
    other = Comparison(object(), None, (), background=None)
    with pytest.raises(PermissionError, match="wrong_study_book"):
        run("D09", lambda *_: other)
    with pytest.raises(PermissionError, match="wrong_study_stage"):
        run("D09", lambda *_: WriterStudy(None, other, None, None, None))
    with pytest.raises(PermissionError, match="wrong_study_stage"):
        run("D12", lambda *_: PlanStudy(None, other, None, None, None))
    with pytest.raises(PermissionError, match="wrong_study_stage"):
        run("E14", lambda *_: None)
