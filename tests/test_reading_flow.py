"""N08. Real candidates, frozen approvals, independent streams and one blinded comparison."""

import pytest

from novel.verify import extract, overlap, review
from novel.writing.draft import handoff
from tests import test_draft as draft
from tests import test_review_flow as flow
from tests.test_preflight_ordinary import approved as approved
from tests.test_preflight_ordinary import assigned as assigned
from tests.test_preflight_ordinary import base as base
from tests.test_preflight_ordinary import comparison_for as comparison_for
from tests.test_preflight_ordinary import fixture as fixture
from tests.test_preflight_ordinary import library as library
from tests.test_preflight_ordinary import opened as opened
from tests.test_preflight_ordinary import planned as planned
from tests.test_preflight_ordinary import ready as ready
from tests.test_preflight_ordinary import released as released
from tests.test_preflight_ordinary import source as source
from tests.test_preflight_ordinary import terminal
from tests.test_revise_writer import tape
from tests.test_transfer import action

pytestmark = [pytest.mark.offline, pytest.mark.parametrize("opened", ["later"], indirect=True)]
OLD = "沈禾翻开原账册，当着许川的面查验名册。他查清1号船已靠过岸，便站在渡口目送渡船。"
NEW = "沈禾翻开原账册，当着许川的面查验名册。沈禾查清1号船已靠过岸，便站在渡口目送渡船。"


def evidence(line):
    return action(line, "沈禾", "原账册", "查验", "已查清", "查清1号船")


def compare(approved, library, doubt):
    audit = flow.audit(approved)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    assert packet.mode == "compare"
    answer = flow.samples.comparison(packet)
    answer["逐项裁定"][0].update(阅读疑点=doubt, 理由="这里的他可能使人错认查船者。")
    call = audit.gateway.prepare(audit.job(1)).frozen
    replay, gw = draft.transport(approved[1], 1, call, answer)
    flow.audit(approved, gw).execute(1)
    replay.finish()
    assert audit.result().passed
    probe = terminal.compare.run(overlap, approved, library, effective=review.assessed)
    report = probe.run()
    assert report.passed
    return probe, report


def reader(approved, checked, replay=None, **kwargs):
    from novel.verify.reading import Reading

    return Reading(draft.prepare(approved, replay), *checked, **kwargs)


def send(state, checked, card, answer):
    run = reader(state, checked)
    assert run.schedule() == card
    job = run.job()
    assert job.schema.key.card == card
    gateway = run.release.writing if card == "V04" else run.release.gateway
    packet = gateway.prepare(job)
    if card == "V04":
        replay = tape(state, packet, answer)
    else:
        replay, _ = draft.transport(state[1], job.step, packet.frozen, answer)
    reader(state, checked, replay).execute()
    replay.finish()
    return job


def current(state):
    _, (_, svc, store, _), snap, plan = state
    return svc.db.read(lambda c: handoff.load(c, store, snap, plan.task))


def test_case_N08_approved_keep_consumes_only_one_review(approved, library):
    flow.setup_review(approved, OLD, [evidence(OLD)])
    checked = compare(approved, library, "指代")
    start = reader(approved, checked)
    assert start.schedule() == start.schedule() == "W01"
    job = send(approved, checked, "W01", draft.PASS)
    assert job.review_items[0][0].schema.key.card == "W06"
    assert "字数只供估计" in job.review_items[0][1].compiled.user
    send(approved, checked, "W06", {"决定": "保留"})
    assert reader(approved, checked).schedule() == "original"
    assert current(approved) == checked[1].candidate
    from novel.gateway.dispatch import DispatchError

    packet = current(approved).manifest["calls"][0]["packet"]
    assert start.gateway.approval.revoke(packet) == 1
    with pytest.raises((ValueError, DispatchError), match="missing_approval|changed_history"):
        reader(approved, checked).schedule()


def issue(state, library):
    flow.setup_review(state, OLD, [evidence(OLD)])
    checked = compare(state, library, "指代")
    assert reader(state, checked).schedule() == "W01"
    send(state, checked, "W01", draft.PASS)
    return checked


def request():
    return dict(
        决定="试改",
        原句={"段号": 1, "引句": "他查清1号船"},
        前后依据=[{"段号": 1, "引句": "沈禾翻开原账册"}],
        可能误读="可能误认许川是查验者",
        应保留的意思和语气="仍由沈禾查验，保留克制的语气",
        最小范围={"段号": 1, "引句": "他查清1号船已靠过岸，"},
        通过条件="能认出查验者，人物所知与语气不变。",
    )


def stage(state, checked, replacement):
    send(state, checked, "W06", request())
    job = send(state, checked, "W01", draft.PASS)
    target, packet = job.review_items[0]
    assert target.schema.key.card == "V04"
    assert "他查清1号船已靠过岸，" in packet.compiled.user
    send(state, checked, "V04", replacement)
    assert current(state) == checked[1].candidate


def ballot(a, b, *, loss=None):
    def effect(value):
        new = value.startswith("沈禾")
        return dict(原误读="已排除" if new else "存在", 损失或变化=[loss] if new and loss else [])

    return dict(
        决定="甲" if a.startswith("沈禾") else "乙",
        甲引句=a,
        乙引句=b,
        决定性差别="明确用人名承接查验，避免误认许川。",
        甲阅读=effect(a),
        乙阅读=effect(b),
    )


def vote(state, checked, *, loss=None, replacement="沈禾查清1号船已靠过岸，"):
    from novel.core.material import RecordRef

    job = send(state, checked, "W01", draft.PASS)
    target, packet = job.review_items[0]
    assert target.schema.key.card == "W05" and target.schema.key.mode == "revision"
    assert not target.tools and not target.external
    assert all(isinstance(b.source, RecordRef) for b in target.blocks)
    text = packet.compiled.user
    assert "主笔" not in text and "原稿" not in text and "船主等着结账" not in text
    a, b = replacement, "他查清1号船已靠过岸，"
    if text.index(a) > text.index(b):
        a, b = b, a
    answer = ballot(a, b, loss=loss)
    send(state, checked, "W05", answer)
    run = reader(state, checked)
    assert run.schedule() == "assemble"
    assert current(state) == checked[1].candidate
    run.execute()


def test_case_N08_acceptance_requires_fifteen_actual_calls_and_a_new_review(approved, library):
    checked = issue(approved, library)
    stage(approved, checked, "沈禾查清1号船已靠过岸，")
    vote(approved, checked)
    run = reader(approved, checked)
    assert run.schedule() == "verify"
    updated = current(approved)
    assert updated.text == NEW and updated.writer != checked[1].candidate.writer
    assert updated.extract_task != checked[1].candidate.extract_task
    assert not checked[0].confirm(checked[1])
    flow.pickup.send(extract, approved, 1, flow.pickup.answer(evidence(NEW)))
    assert not flow.pickup.agent(extract, approved).schedule()
    fresh = compare(approved, library, "无")
    assert run.settle(*fresh) == "adopted"
    assert reader(approved, fresh).schedule() == "adopted"
    from novel.commit.preflight import writing

    assert run.release.db.read(lambda c: writing.verify(c, run.release, updated)) == tuple(
        call["packet"] for call in updated.manifest["calls"]
    )
    calls = run.release.db.read(
        lambda c: tuple(
            r[0]
            for r in c.execute(
                """SELECT json_extract(d.metadata,'$.key.card') FROM tasks t JOIN task_calls a USING(book_id,task_id)
        JOIN dispatch_replies d ON d.book_id=t.book_id AND d.task_id=t.task_id AND d.attempt=a.attempt
        WHERE t.chapter=1 AND a.state='complete' ORDER BY a.task_id"""
            )
        )
    )
    assert calls == (
        "P07",
        "P02",
        "P08",
        "W01",
        "W04",
        "V01",
        "V02",
        "W01",
        "W06",
        "W01",
        "V04",
        "W01",
        "W05",
        "V01",
        "V02",
    )


@pytest.mark.parametrize("loss", ["承诺强度", "所知"])
def test_case_N08_new_claim_or_knowledge_never_wins(approved, library, loss):
    checked = issue(approved, library)
    inserted = "沈禾答应一定替他作保，" if loss == "承诺强度" else "沈禾早知许川就是失踪的船主，"
    replacement = inserted + "查清1号船已靠过岸，"
    stage(approved, checked, replacement)
    vote(approved, checked, loss=loss, replacement=replacement)
    run = reader(approved, checked)
    assert run.schedule() == "original"
    assert current(approved) == checked[1].candidate and checked[0].confirm(checked[1])
    assert (
        run.release.db.read(
            lambda c: c.execute("SELECT count(*) FROM candidate_repairs").fetchone()[0]
        )
        == 1
    )


@pytest.mark.parametrize(("card", "repair"), [("W06", False), ("W06", True), ("W05", False)])
def test_case_N08_fact_question_returns_to_v02_before_lock(approved, library, card, repair):
    from novel.verify import reading

    checked = issue(approved, library)
    question = "究竟是谁查清了船号？"
    if card == "W06":
        send(approved, checked, card, dict(决定="转核验", 原句=request()["原句"], 疑点=question))
    else:
        stage(approved, checked, "沈禾查清1号船已靠过岸，")
        job = send(approved, checked, "W01", draft.PASS)
        pair = [
            b.text.split("\n", 1)[1] for b in job.review_items[0][0].blocks if b.slot == "匿名片段"
        ]
        send(
            approved,
            checked,
            card,
            dict(
                决定="需复核", 甲引句=pair[0], 乙引句=pair[1], 决定性差别=question, 争议位置="两稿"
            ),
        )
        assert reader(approved, checked).schedule() == "assemble"
        reader(approved, checked).execute()
        assert current(approved) == checked[1].candidate
    run = reader(approved, checked)
    assert run.schedule() == "recheck"
    doc = current(approved)
    db = run.release.db

    def active(c):
        return reading.fence(c, run.release.store, run.release.snapshot, doc)

    assert not db.read(active)
    audit = flow.audit(approved)
    assert audit.recheck_reading() == (2,)
    packet = audit.packet(2)
    full = audit.gateway.prepare(audit.job(2))
    assert "究竟是谁查清了船号" in full.compiled.user
    answer = flow.samples.comparison(packet)
    if repair:
        item = answer["逐项裁定"][-1]
        item.pop("阅读疑点")
        item.update(
            判定="返修正文",
            已查范围=[1],
            最小范围=[1],
            欠缺条件="查验主体不明",
            通过条件="查验者是沈禾。",
        )
    replay, gw = draft.transport(approved[1], 2, full.frozen, answer)
    flow.audit(approved, gw).execute(2)
    replay.finish()
    if repair:
        from novel.verify.revise import Revision

        assert audit.result().status == "revision" and not db.read(active)
        worker = Revision(run.release, *checked)
        assert worker.schedule() == "W01"
        assert worker.job().review_items[0][0].schema.key.card == "V04"
    else:
        assert audit.result().passed and db.read(active)


@pytest.mark.parametrize("path", ["no_funds", "unchanged"])
def test_case_N08_no_funds_or_no_change_never_repeats_w06(approved, library, path):
    checked = issue(approved, library)
    if path == "no_funds":
        send(approved, checked, "W06", request())
        assert reader(approved, checked, chapter_remaining_fen=0).schedule() == "original"
    else:
        stage(approved, checked, request()["最小范围"]["引句"])
        run = reader(approved, checked)
        assert run.schedule() == "assemble"
        run.execute()
    run = reader(approved, checked)
    assert run.schedule() == "original" and current(approved) == checked[1].candidate
    assert (
        run.release.db.read(
            lambda c: c.execute(
                """SELECT count(*) FROM task_calls JOIN tasks USING(book_id,task_id)
        WHERE acceptance IN ('W06','W05')"""
            ).fetchone()[0]
        )
        == 1
    )


@pytest.mark.parametrize("gap", [True, False])
def test_case_N08_new_observer_or_missing_evidence_retires_trial_and_restores_original(
    approved, library, gap
):
    from novel.commit.preflight import writing
    from novel.verify.reading import runner

    checked = issue(approved, library)
    stage(approved, checked, "沈禾查清1号船已靠过岸，")
    vote(approved, checked)
    work = reader(approved, checked)
    release = work.release
    trial = current(approved)
    with pytest.raises(ValueError, match="pending_reading"):
        release.db.read(lambda c: writing.verify(c, release, trial))
    event = evidence(NEW)
    event["感知者"] = [dict(原称="许川", 所见所闻="查清1号船")]
    flow.pickup.send(extract, approved, 1, flow.pickup.answer(event))
    pick = flow.pickup.agent(extract, approved)
    assert not pick.schedule()
    if gap:
        second = flow.audit(approved)
        assert second.schedule() == (1,)
        data = flow.samples.comparison(second.packet(1))
        row = data["逐项裁定"][0]
        row.pop("阅读疑点")
        row.update(判定="补查证据", 待查处=[dict(对象="许川", 缺哪一步="许川是否看到船号")])
        replay, gw = draft.transport(
            approved[1], 1, second.gateway.prepare(second.job(1)).frozen, data
        )
        flow.audit(approved, gw).execute(1)
        replay.finish()
        assert second.result().status == "evidence"
    else:
        compare(approved, library, "无")

    def against(s, parent):
        assert s == release.snapshot and parent == trial.parent
        return terminal.compare.run(overlap, approved, library, effective=review.assessed)

    # A restart after V02 and comparison must consume the same evidence, not another call.
    assert runner.resume(release, flow.audit(approved), pick, against) is None
    assert current(approved) == checked[1].candidate
    assert reader(approved, checked).schedule() == "retired"
    restored = current(approved)
    from novel.verify.revise import writer

    # The discarded revision never enters the story but was disclosed before any title.
    history = writer.disclosures(release, restored)
    assert history[-1].source.category == "返修实发"
    assert history[-1].reason == trial.manifest["calls"][-1]["packet"]
    assert release.db.read(lambda c: writing.verify(c, release, restored)) == (
        restored.manifest["calls"][0]["packet"],
    )
    assert checked[0].confirm(checked[1])


@pytest.mark.parametrize("card", ["W06", "W05"])
def test_case_N08_refused_optional_read_keeps_only_actual_disclosures(approved, library, card):
    from novel.commit.preflight import writing

    if card == "W05":
        checked = issue(approved, library)
        stage(approved, checked, "沈禾查清1号船已靠过岸，")
    else:
        flow.setup_review(approved, OLD, [evidence(OLD)])
        checked = compare(approved, library, "指代")
    run = reader(approved, checked)
    assert run.schedule() == "W01"
    job = run.job()
    assert job.review_items[0][0].schema.key.card == card
    quote = job.blocks[4].text.splitlines()[0]
    denial = dict(
        范围="件1",
        决定="需改写",
        原句=[],
        依据=[dict(材料别号="限制", 段号=1, 引句=quote)],
        最小处置="检查限制是否清楚。",
        复查条件="改写前不能发送。",
    )
    send(approved, checked, "W01", dict(条目=[denial]))
    if card == "W05":
        assert run.schedule() == "assemble"
        run.execute()
    assert reader(approved, checked).schedule() == "original"
    target = job.review_items[0][0].request.task_id
    release = run.release
    assert release.service.latest(target) is None
    disclosure = release.db.read(
        lambda c: c.execute(
            "SELECT outcome,disclosure FROM candidate_repairs WHERE book_id=?", (release.book,)
        ).fetchone()
    )
    if card == "W05":
        assert disclosure["outcome"] == "invalid" and "他查清1号船" in disclosure["disclosure"]
    else:
        assert disclosure is None
    original = current(approved)
    assert original == checked[1].candidate
    assert release.db.read(lambda c: writing.verify(c, release, original)) == (
        original.manifest["calls"][0]["packet"],
    )
