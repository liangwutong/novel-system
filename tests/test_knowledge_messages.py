"""Exercise actual P07, P08, W01 and W04 messages after locking the previous scene."""

import pytest

from tests import continuation_fixtures, test_continue_window, test_draft, test_review_flow
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.integration.learning.replay import Script
from tests.test_candidate_extract import statement
from tests.test_continue_chapter import write_next
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import next_plan as next_plan
from tests.test_knowledge_memory import FULL, PLAIN
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source

pytestmark = [
    pytest.mark.offline,
    pytest.mark.usefixtures("released"),
    pytest.mark.parametrize("opened", ["later"], indirect=True),
]


EARLY = "我答应带你妹妹渡河"
CHANGE = "更正，渡船临时停运，客人请走东门"
NOTICE = "下面是要查对的货票号，别记错了。" + " ".join(f"F{i:05d}" for i in range(287))


@pytest.fixture
def wide():
    return False


@pytest.fixture(autouse=True)
def conversation(monkeypatch, left, wide):
    line = continuation_fixtures.line
    if left == CHANGE:
        assert len(NOTICE) > 2000
        statements = [
            (f"许川向沈禾说：“{words}。”", words, words) for words in (EARLY, NOTICE, CHANGE)
        ]
        result = "沈禾翻开原账册，在渡口查验名册，查清1号船，抬头目送渡船。"
        first = "".join(x[0] for x in statements) + result
    else:
        point = {None: "在开口前已离开", PLAIN: "听完前半句便离开", FULL: "听到最后才离开"}[left]
        first = f"许川低声说：“{FULL}。”沈禾{point}，转去翻开原账册，在渡口查验名册，查清1号船，抬头目送渡船。"
        statements = [(first, PLAIN if wide == "short" else FULL, left)]

    def source_line(n):
        return first if n == 1 else line(n)

    setup = test_review_flow.setup_review

    def hearing(approved, text, events=None):
        if text == first:
            if wide:
                # The action shares a paragraph with a separately extracted utterance.
                events[0]["感知者"][0]["所见所闻"] = first
            if left == CHANGE:
                events[0]["引句"][0]["引句"] = result
            said = [
                dict(
                    statement("言语", phrase),
                    主体="许川",
                    对象="渡船",
                    后态="已说出",
                    感知者=[dict(原称="沈禾", 所见所闻=heard)] if heard else [],
                    附项=dict(命题=words, 听者=["沈禾"], 来源="本人发言"),
                )
                for phrase, words, heard in statements
            ]
            events = [*events, *said]
        return setup(approved, text, events)

    compare = test_review_flow.samples.comparison

    def compare_action(packet, **kwargs):
        reply = compare(packet, **kwargs)
        # A single paragraph covers multiple changes. Bind only the witnessed
        # action to the intended result, not everything the characters said.
        if packet.aggregate.candidate.text == first:
            (action,) = (i for i, r in packet.changes.items() if r.item.种类 == "行动")
            for issue in packet.issues:
                if issue.target and not issue.changes:
                    reply["逐项裁定"][issue.id - 1]["依据"].append(dict(类型="变化", 编号=action))
        return reply

    monkeypatch.setattr(test_review_flow.samples, "comparison", compare_action)
    monkeypatch.setattr(test_review_flow, "setup_review", hearing)
    monkeypatch.setattr(continuation_fixtures, "line", source_line)
    monkeypatch.setattr(test_continue_window, "line", source_line)


def _capture(opened, monkeypatch, *, shift=None):
    captured = {}
    call = Script.__call__

    def inspect(self, *args, **kwargs):
        out = call(self, *args, **kwargs)
        (role, _), body, _ = self.calls[-1]
        captured[role] = body
        return out

    tape = test_draft.tape

    def writer(assigned, packet, *args):
        captured["W04"] = packet.compiled.user
        return tape(assigned, packet, *args)

    monkeypatch.setattr(Script, "__call__", inspect)
    monkeypatch.setattr(test_draft, "tape", writer)
    write_next(opened, shift=shift)
    return captured


@pytest.mark.parametrize("left", [CHANGE])
def test_case_N02_correction_reaches_writer_after_an_oversize_dispatch(
    next_plan, opened, monkeypatch, left
):
    captured = _capture(opened, monkeypatch)
    for role in ("P07", "P08", "W01", "W04"):
        assert EARLY in captured[role] and CHANGE in captured[role]
    for role in ("P08", "W04"):
        assert NOTICE not in captured[role]


@pytest.mark.parametrize("left", [None, PLAIN, FULL], ids=["before", "half", "all"])
def test_case_N02_actual_frozen_writer_and_public_plan_have_only_heard_fragment(
    next_plan, opened, monkeypatch, left
):
    captured = _capture(opened, monkeypatch)
    assert ("已接收" in captured["W01"]) == (left is not None)
    assert FULL in captured["P07"] and "实收" in captured["P07"]
    assert ('"实收":[[1,' in captured["P07"]) == (left is not None)
    for role in ("P08", "W04"):
        assert (PLAIN in captured[role]) == (left is not None)
        assert ("除非水退" in captured[role]) == (left == FULL)
        assert "实收" not in captured[role]


@pytest.mark.parametrize("left", [PLAIN])
def test_case_N02_locked_action_object_does_not_choose_next_listener(first_lock, opened, left):
    from novel.planning.chapter.continuation import read

    _, (_, (_, service, store, _), _, _), _, _ = opened

    def restore(target):
        return service.db.read(
            lambda c: read(
                c, store, first_lock.actual, first_lock.receipt_id, moment=0, target=target
            )
        )

    current = restore("实体1")
    assert current.direct and current.pin.quote == "查清1号船"
    assert ("实体2", "原账册") in current.spellings
    assert [block.text for block in current.heard] == [left]
    assert restore(None).heard == current.heard
    assert not restore("旁观").heard
    assert not restore("拟议人物:过客").heard


@pytest.mark.parametrize("left,wide", [(None, True), (PLAIN, True), (PLAIN, "short")])
def test_case_N02_shared_action_cannot_restore_unheard_words(
    next_plan, first_lock, opened, monkeypatch, left
):
    from novel.memory import continuity

    _, (_, (_, service, store, _), _, _), _, _ = opened
    chain = service.db.read(
        lambda c: continuity.read(c, store, first_lock.actual, receipt=first_lock.receipt_id)
    )
    public = chain.visible(chain.entity("实体1"))
    observed = [p.citation.quote for p in public.events if p.kind == "行动"]
    assert "查清1号船" in observed
    assert not chain.projection.permits_speech(1, chain.tail[-1])
    (speaker,) = {
        p.entity
        for ev in chain.projection.events
        if ev.row.item.种类 == "言语"
        for p in ev.parties
        if p.role == "主体"
    }
    # This occurrence has not been bound to a speaker identity.
    assert speaker is None and not chain.projection.permits_speech(speaker, chain.tail[-1])
    assert all("除非水退" not in k.text for k in public.known)
    assert all("除非水退" not in q for q in observed)
    captured = _capture(opened, monkeypatch)
    for role in ("P08", "W04"):
        assert "查清1号船" in captured[role]
        assert (PLAIN in captured[role]) == (left == PLAIN)
        assert "除非水退" not in captured[role]


@pytest.mark.parametrize("left,wide", [(FULL, True)])
def test_case_N02_shared_action_preserves_complete_hearing(first_lock, opened):
    from novel.memory import continuity

    _, (_, (_, service, store, _), _, _), _, _ = opened
    chain = service.db.read(
        lambda c: continuity.read(c, store, first_lock.actual, receipt=first_lock.receipt_id)
    )
    public = chain.visible(chain.entity("实体1"))
    assert chain.projection.permits_speech(1, chain.tail[-1])
    assert FULL in [k.text for k in public.known]
    assert any(FULL in p.citation.quote for p in public.events if p.kind == "行动")


@pytest.mark.parametrize("left", [FULL])
def test_case_E14_undated_shift_keeps_z1_private_after_reopening(next_plan, opened, monkeypatch):
    captured = _capture(opened, monkeypatch, shift="三日前目送渡船")
    for role in ("P07", "P02"):
        assert "另起时段" in captured[role] and "查清1号船" in captured[role]
    for role in ("P08", "W04"):
        assert "查清1号船" not in captured[role] and PLAIN not in captured[role]
        assert "三日前目送渡船" in captured[role]


@pytest.fixture
def same_day(monkeypatch):
    from novel.writing.release import Release

    initial = Release.__init__

    def dated(self, *args, **kw):
        initial(self, *args, **dict(kw, moment=1))

    monkeypatch.setattr(Release, "__init__", dated)


@pytest.mark.usefixtures("same_day")
@pytest.mark.parametrize("left", [FULL])
@pytest.mark.parametrize("shift", [None, "梦醒后目送渡船"])
def test_case_E14_first_scene_cut_case_N02_dated_hearing_after_restart(
    next_plan, opened, monkeypatch, library, shift
):
    from novel.memory.replay import Replay
    from novel.planning.chapter.continuation import read
    from tests.test_continue_chain import checked, complete

    writers = []
    tape = test_draft.tape

    def capture(assigned, packet, *args):
        writers.append(packet.compiled.user)
        return tape(assigned, packet, *args)

    monkeypatch.setattr(test_draft, "tape", capture)
    second = write_next(opened, shift=shift)
    frames = complete(opened, second, checked(second, library), library)
    assert all(p.moment == 1 for p in frames)
    cuts = [p.request.payload.get("time_start") for p in frames]
    assert cuts == [None, 1 if shift else None, None]
    # Compare actual W04 inputs with and without a cut, holding the day constant.
    assert len(writers) == 2
    assert [(FULL in text) for text in writers] == [not shift, not shift]
    _, (_, (_, svc, store, _), _, _), _, _ = opened
    lock = Replay(svc, store).resume().receipt
    cue = svc.db.read(lambda c: read(c, store, lock.actual, lock.receipt_id, moment=1))
    assert (FULL in [b.text for b in cue.heard]) == (not shift)
