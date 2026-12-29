"""E14. Advancing the chapter never resets a transferred object or private evidence."""

from types import SimpleNamespace as S

import pytest

from novel.commit.publish import Publisher
from novel.core.material import MaterialError
from novel.memory import transfer
from novel.verify import extract, overlap, review
from tests import test_candidate_overlap as compare
from tests import test_review_flow as flow
from tests.continuation_fixtures import ordinary_first as ordinary_first
from tests.test_continue_chapter import second_draft as second_draft
from tests.test_continue_window import first_lock as first_lock
from tests.test_continue_window import next_plan as next_plan
from tests.test_continuity import second_lock
from tests.test_publish_ordinary import approved as approved
from tests.test_publish_ordinary import assigned as assigned
from tests.test_publish_ordinary import base as base
from tests.test_publish_ordinary import comparison_for as comparison_for
from tests.test_publish_ordinary import fixture as fixture
from tests.test_publish_ordinary import library as library
from tests.test_publish_ordinary import opened as opened
from tests.test_publish_ordinary import ordinary_case as ordinary_case
from tests.test_publish_ordinary import planned as planned
from tests.test_publish_ordinary import ready as ready
from tests.test_publish_ordinary import released as released
from tests.test_publish_ordinary import source as source
from tests.test_transfer import action, item, page

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_provisional_cannot_go_back_to_opening_owner(tmp_path, ordinary_case):
    gate, request = ordinary_case
    first = Publisher(gate).submit(request)
    second = second_lock(gate, request, first, True, "原件")
    snapshot = second.actual
    plan = S(
        chapter=3,
        start_receipt=second.receipt_id,
        graph=S(entities={}),
        position=S(actions=(), requirements=()),
    )

    def trial(data, receipt=second.receipt_id):
        f = page(tmp_path, transfer, [data], book=gate.book, chapter=317)
        doc = S(chapter=3, version=f.version, branch="甲", manifest={"calls": [{"moment": 3}]})
        agg = S(changes=f.changes, candidate=doc)
        plan.start_receipt = receipt
        return gate.db.read(lambda c: transfer.trial(c, gate.store, snapshot, plan, agg))

    wrong = trial(item("许川再次从沈禾手中接过原账册。"))
    assert wrong.unresolved and wrong.amount("实体2", "持有", "实体3") == 1
    returned = trial(item("许川将原账册交还沈禾。", giver="许川", recipient="沈禾"))
    assert not returned.unresolved and returned.amount("实体2", "持有", "实体1") == 1
    with pytest.raises(MaterialError):
        trial(item("许川再次从沈禾手中接过原账册。"), first.receipt_id)
    from novel.memory.continuity import read

    assert gate.db.read(lambda c: read(c, gate.store, snapshot, day=3)).holding(2, 3)


def unauthorized(line):
    return dict(
        flow.pickup.statement("权限", line),
        主体="沈禾",
        对象="渡口",
        前态="无",
        后态="已获授权",
        感知者=[],
        附项=dict(授予方="许川", 事项="封航", 范围="渡口", 起止="永久", 条件="无", 转授限制="无"),
    )


@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_unsupported_permission_cannot_enter_the_adopted_chain(tmp_path, ordinary_case):
    gate, request = ordinary_case
    first = Publisher(gate).submit(request)
    plan = S(
        chapter=2,
        start_receipt=first.receipt_id,
        graph=S(entities={}),
        position=S(actions=(), requirements=()),
    )
    claim = unauthorized("许川授予沈禾封航的权限，范围是渡口。")
    f = page(tmp_path, transfer, [claim], book=gate.book, chapter=311)
    doc = S(chapter=2, version=f.version, branch="甲", manifest={"calls": [{"moment": 2}]})
    agg = S(changes=f.changes, candidate=doc)
    view = gate.db.read(lambda c: transfer.trial(c, gate.store, first.actual, plan, agg))
    assert view.unresolved == [((2, 1, 1), "新增权限缺少已核依据")]

    # Even a purported successful verdict does not constitute a grant at the lock fence.
    from novel.commit.preflight.events import observed

    plan.task = doc.parent = 100
    plan.branch = doc.branch
    plan.receipt = doc.manifest["plan"] = "test"
    plan.permit = None
    chain = S(
        snapshot=first.actual,
        status="passed",
        receipt=1,
        aggregate=agg,
        store=gate.store,
        context=S(terminal=False, issues=()),
    )
    with pytest.raises(MaterialError, match="unproved_permission"):
        gate.db.read(lambda c: observed(c, first.actual, plan, chain, None))

    # Restore each side of a repeated passage even when both versions have identical text.
    from novel.verify.overlap.internal import history
    from novel.verify.review.ledger import encode, restore

    prior = gate.db.read(lambda c: history(c, gate.store, first.actual))
    repeated = page(
        tmp_path, transfer, [prior[0].changes[0].item.model_dump()], book=gate.book, chapter=312
    )
    marks = overlap.scan(
        repeated.version, repeated.changes, history=((x.version, x.changes) for x in prior)
    )
    assert marks and restore(encode(marks), repeated, prior) == marks
    assert marks[0].citations[0].source != marks[0].citations[1].source
    with pytest.raises(MaterialError):
        restore(encode(marks), repeated)


def checked(assigned, library):
    """Receive a real W04 candidate. Continue through V01, V02 and C08 with fixed replies."""
    from tests.test_continue_chapter import line

    _, case, s, plan = assigned
    n = plan.chapter
    event = action(
        line(n), "沈禾", "原账册", "查验", ("核实到港" if n == 2 else "核完末行"), f"查清{n}号船"
    )
    event["感知者"] = [dict(原称="沈禾", 所见所闻=f"查清{n}号船")]
    source = flow.pickup.agent(extract, assigned)
    assert source.schedule() == (1,)
    job = source.job(1)
    previous = any(b.slot == "前态" and b.text == plan.start[0] for b in job.blocks)
    assert previous is not plan.proposal.场次与候选材料编号[0].time_cut
    flow.pickup.send(extract, assigned, 1, flow.pickup.answer(event))
    assert source.result().changes[0].source.quote == line(n)
    assert (
        source.db.read(
            lambda c: transfer.candidate(c, case[2], s, plan.task, branch=plan.branch)
        ).amount("实体2", "持有", "实体1")
        == 1
    )
    audit = flow.audit(assigned)
    assert audit.schedule() == (1,)
    packet = audit.packet(1)
    assert packet.mode == "compare"
    assert any(q.quote == plan.start[0] for q in packet.origins.values()) is previous
    assert all("已锁零章" not in b.text for b in packet.blocks)
    req = audit.gateway.prepare(audit.job(1))
    replay, gw = flow.pickup.transport(case, 1, req.frozen, flow.samples.comparison(packet))
    flow.audit(assigned, gw).execute(1)
    replay.finish()
    result = audit.result()
    assert result.passed
    probe = compare.run(overlap, assigned, library, effective=review.assessed)
    report = probe.run()
    if report.status == "verify":
        report = probe.resolve(report, review.overlap_verdicts(case[2]))
    assert report.passed and len(probe.locked) == n - 1
    return result, probe, report


@pytest.fixture
def second_checked(second_draft, library):
    return checked(second_draft, library)


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_verified_seam_and_real_locked_history(second_checked, second_draft):
    verdict, worker, report = second_checked
    assert verdict.aggregate.candidate == report.candidate
    assert worker.confirm(report)
    assert worker.locked[0].changes[0].item.附项.结果 == "查清1号船"
    assert verdict.aggregate.changes[0].item.附项.结果 == "查清2号船"


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize("opened", ["later"], indirect=True)
def test_case_E14_drafting_refuses_changed_or_missing_seam(second_draft):
    from copy import deepcopy

    from novel.verify.extract.materials import seam
    from novel.writing.draft.handoff import load

    _, (_, svc, store, _), snapshot, plan = second_draft
    original = svc.db.read(lambda c: load(c, store, snapshot, plan.task))
    for mode in ("missing", "duplicate", "digest", "span"):
        draft = deepcopy(original)
        blocks = draft.manifest["calls"][0]["origins"]["blocks"]
        pin = next(p for p in blocks if p[0] == "接缝")
        if mode == "missing":
            blocks.remove(pin)
        elif mode == "duplicate":
            blocks.append(pin)
        elif mode == "digest":
            pin[2] = "0" * 64
        else:
            pin[1]["spans"][0]["start"] -= 1
        with pytest.raises(MaterialError, match="wrong_chapter_seam"):
            svc.db.read(lambda c, draft=draft: seam(c, store, snapshot, plan, draft))
