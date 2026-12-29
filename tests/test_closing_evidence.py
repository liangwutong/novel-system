"""K05. Final duties use locked words, never an anticipated ending."""

from dataclasses import astuple, replace

import pytest

from novel.gateway.dispatch import DispatchError
from tests import test_planning_ending as closing
from tests.test_planning_ending import comparison_for as comparison_for
from tests.test_planning_ending import end as end
from tests.test_planning_ending import fixture as fixture
from tests.test_planning_ending import opened as opened
from tests.test_planning_ending import ready as ready
from tests.test_planning_ending import source as source

pytestmark = pytest.mark.offline


def prior_answer(last_root):
    ending, (_, svc, store, _), _, s, p = last_root
    evidence = svc.db.read(lambda c: ending.fulfilled(c, store, s, p))
    assert set(evidence) == {3} and not p.requirements
    q = evidence[3][-1]
    assert q.source.local_id == 1 and "许川" in q.quote
    answer = closing.propose()
    answer["必要结果"][0].update(已有位置=f"第1章第{q.spans[0].paragraph}段", 已有原句=q.quote)
    answer.update(
        依据="交接已在前文完成，末场只写其后果。",
        终章责任=list(ending.duties(p.actions)),
        必要前提=[],
    )
    return answer


def close(last_root):
    ending, (_, svc, store, _), gw, s, p = last_root
    answer = prior_answer(last_root)
    work = ending.Closing(gw, store, closing.ROLES)
    assert work.schedule() == (1,)
    packet = work.job(1)
    claim = answer["必要结果"][0]
    assert any(b.text == claim["已有原句"] for b in packet.blocks)
    assert claim["已有位置"] in gw.prepare(packet).compiled.user
    assert closing.send(last_root, answer).status() == "review"
    assert closing.send(last_root, closing.review()).status() == "P07"
    permit = svc.db.read(lambda c: ending.approval(c, s, p))
    assert permit.requirements == () and permit.duties == ending.duties(p.actions)
    return permit


@pytest.mark.parametrize("mode", ["read", "replan"])
def test_case_K05_report_saved_closing_stop_before_dispatch(end, mode):
    from ops.story_planning import resume

    _, (_, svc, store, _), _, snapshot, pos = end
    answer = (
        closing.propose("继续普通章")
        if mode == "replan"
        else dict(决定="缺材料", 未知项=["原账册持有人"], 待核范围=[1])
    )
    work = closing.send(end, answer)
    assert work.status() == mode

    def again(send):
        return resume(
            None,
            None,
            svc,
            store,
            (None, None, snapshot),
            "D12",
            send=send,
            permit=None,
            replay=None,
        )

    progress = again(False)
    assert progress == again(True)
    assert progress["stage"] == "D10" and progress["next_role"] == "F03"
    assert progress["blocked"] == mode and progress["task"] == pos.task
    assert progress["resume_when"]
    if mode == "replan":
        assert progress["rearrangement"] == dict(
            direction="推迟", start=1, planned_end=1, fixed=True, receipt=pos.start_receipt
        )
    else:
        assert progress["records"] == [1]
        assert "原账册持有人" not in str(progress)


def test_case_K05_last_slot_can_request_more_work_without_a_permit(end):
    ending, (_, svc, _, _), _, s, p = end
    answer = closing.propose("继续普通章")
    work = closing.send(end, answer)
    assert work.status() == "replan" and not work.schedule()
    change = work.rearrangement()
    assert change.start == 1 and change.direction == "推迟" and change.fixed
    assert change.snapshot == s and change.receipt == p.start_receipt
    with pytest.raises(ValueError, match="closing_review_required"):
        svc.db.read(lambda c: ending.approval(c, s, p))


def test_case_K05_open_ending_cannot_waive_a_named_result(end):
    answer = closing.propose()
    answer["可留白处"] = ["许川收到原账册"]
    with pytest.raises(DispatchError):
        closing.send(end, answer)


def test_case_K05_optional_future_question_needs_no_extra_action(end):
    ending, (_, svc, _, _), _, s, p = end
    answer = closing.propose()
    answer["可留白处"] = ["许川明年会不会重开船行"]
    assert closing.send(end, answer).status() == "review"
    work = closing.send(end, closing.review())
    assert work.status() == "P07" and work.rearrangement() is None
    assert svc.db.read(lambda c: ending.approval(c, s, p)).requirements == (3,)


@pytest.fixture
def tentative(monkeypatch):
    from novel.bootstrap import intake

    submit = intake.submit

    def tentative(*args, **kw):
        kw["chapters"] = None
        return submit(*args, **kw)

    monkeypatch.setattr(intake, "submit", tentative)


@pytest.mark.parametrize("opened", ["three"], indirect=True)
def test_case_K05_early_close_of_a_tentative_outline_needs_rearrangement(tentative, end):
    worker = closing.send(end, closing.propose())
    assert worker.status() == "replan" and not worker.schedule()
    change = worker.rearrangement()
    assert (
        change.start == 1
        and change.direction == "提前"
        and not change.fixed
        and change.planned_end == 3
    )
    from ops.story_planning import _status

    saved = worker.db.read(lambda c: _status(c, change.snapshot))
    shift = saved["rearrangement"]
    assert shift["direction"] == change.direction and not shift["fixed"]
    assert (shift["start"], shift["planned_end"]) == (1, 3)


def test_case_K05_newly_confirmed_forecast_keeps_both_estimates_bound(end):
    from novel.planning.bounds import Interval

    api, (_, svc, _, _), _, snapshot, p = end
    closing.send(end, closing.propose())
    closing.send(end, closing.review())
    after, chosen = closing.certificate(end)
    n = p.length.low + 50
    revised = replace(chosen, words=Interval(n, n), trial="d" * 64)

    def confirm(c):
        def issue(plan):
            return api.issue(c, snapshot, after, p, 3, lambda *_: plan)

        with pytest.raises(ValueError, match="stale_closing"):
            api.approval(c, snapshot, replace(p, length=revised.words))
        permit = issue(revised)
        assert issue(revised) == permit
        with pytest.raises(ValueError, match="different_permit"):
            issue(replace(revised, words=p.length))
        c.execute("INSERT INTO book_snapshots VALUES(?,?,?,?,?,?,?,?,?)", astuple(after))
        c.execute(
            "UPDATE book_head SET snapshot_id=? WHERE book_id=?", (after.snapshot_id, after.book_id)
        )
        return permit

    permit = svc.db.write(confirm)
    assert svc.db.read(lambda c: api.active(c, after, permit.digest)) == permit
