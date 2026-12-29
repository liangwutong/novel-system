"""E03. Provisional evidence, independent review, correction and a fresh comparison."""

from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.gateway.dispatch import DispatchError
from novel.planning import ending
from novel.verify import extract
from novel.workflow import graph
from tests import test_candidate_extract as pickup
from tests import test_review_protocol as samples
from tests.test_candidate_extract import approved as approved
from tests.test_candidate_extract import assigned as assigned
from tests.test_candidate_extract import base as base
from tests.test_candidate_extract import comparison_for as comparison_for
from tests.test_candidate_extract import end as end
from tests.test_candidate_extract import fixture as fixture
from tests.test_candidate_extract import opened as opened
from tests.test_candidate_extract import planned as planned
from tests.test_candidate_extract import ready as ready
from tests.test_candidate_extract import released as released
from tests.test_candidate_extract import source as source
from tests.test_transfer import item

pytestmark = pytest.mark.offline
WHO = Receiver("V02", "deepseek", "cn", 0, False, False)
DONE = "许川从沈禾手里接过原账册。"
INTENT = "许川伸手去接沈禾手里的原账册。"


def setup_review(approved, line, events=None):
    pickup.draft.write(approved, line)
    pickup.send(
        extract, approved, 1, pickup.answer(*(events if events is not None else [item(line)]))
    )
    return pickup.agent(extract, approved).result()


def audit(approved, client=None, **kwargs):
    from novel.verify.review import Audit

    return Audit(
        client or pickup.prepare(approved).gateway,
        approved[1][2],
        WHO,
        approved[2],
        approved[3].task,
        **kwargs,
    )


def send(approved, step, mode, *, adapt=None, withdraw=None, **kw):
    run = audit(approved, **kw)
    assert run.schedule() == (step,) and run.schedule() == (step,)
    packet = run.packet(step)
    assert packet.mode == mode
    req = run.job(step)
    full = run.gateway.prepare(req)
    assert (
        req.schema.key.mode == mode
        and req.purpose == "review"
        and not req.tools
        and not req.external
    )
    if mode == "independent":
        assert "沈禾须亲手" not in full.compiled.user
        assert all(b.slot not in ("实际变化", "必核项", "许可", "硬条件") for b in req.blocks)
        response = samples.reading(packet)
    else:
        assert "沈禾须亲手" in full.compiled.user
        response = samples.comparison(packet, withdraw=withdraw)
    if adapt:
        adapt(response)
    replay, client = pickup.transport(approved[1], step, full.frozen, response)
    result = audit(approved, client, **kw).execute(step)
    replay.finish()
    assert run.execute(step) == result
    return response


def test_case_E03_correct_change_first_then_require_a_narrow_rewrite(approved):
    from novel.verify import review

    agg = setup_review(approved, INTENT)
    assert len(agg.changes) == 1
    _, (_, svc, store, _), s, plan = approved
    send(approved, 1, "independent")
    send(approved, 2, "compare", withdraw=1)
    # Only the extraction changes. The writer's bytes, head and permit do not.
    run = audit(approved)
    assert run.schedule() == (3,) and not run.packet(3).aggregate.changes
    response = send(approved, 3, "compare")
    assert any(i["判定"] == "返修正文" for i in response["逐项裁定"])
    assert run.schedule() == ()
    report = audit(approved).result()
    assert not report.passed and report.status == "revision" and report.repairs
    assert any(target.startswith("委托") for _, target in report.hard_targets)
    assert report.aggregate.digest != agg.digest and report.aggregate.candidate.text == INTENT
    assert report.repairs[0].最小范围 and report.repairs[0].通过条件
    assert report == svc.db.read(lambda c: review.results(c, store, s, plan.task))
    assert svc.db.read(lambda c: extract.results(c, store, s, plan.task)) == agg
    with pytest.raises(ValueError):
        svc.db.read(lambda c: review.effective(c, store, s, plan.task))
    assert svc.db.read(lambda c: graph.head(c, s.book_id)) == s
    assert svc.db.read(lambda c: ending.active(c, s, plan.permit)).chapter == 1
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())


def test_case_E03_completed_event_passes_for_one_version_and_closed_set(approved):
    from novel.verify import review
    from novel.verify.overlap import Question

    agg = setup_review(approved, DONE)
    q = Question("c" * 64, "核对本书前情与当章交接的对象", agg.changes[0].citations)
    questions = (q,)
    send(approved, 1, "independent", questions=questions)
    with pytest.raises(ValueError, match="changed_review"):
        audit(approved, questions=(replace(q, reason="换问题"),)).schedule()
    send(approved, 2, "compare", questions=questions)
    run = audit(approved, questions=questions)
    report = run.result()
    assert report.passed and not report.repairs and report.aggregate == agg
    assert run.schedule() == () and run.result() == report
    _, (_, svc, store, _), s, plan = approved
    assert svc.db.read(lambda c: review.effective(c, store, s, plan.task)) == agg
    verdicts = review.overlap_verdicts(store)
    assert svc.db.read(lambda c: verdicts(c, s, plan.task, agg.digest, questions)) == (
        report.receipt,
        {q.id: "通过"},
    )
    with pytest.raises(ValueError):
        svc.db.read(lambda c: verdicts(c, s, plan.task, "f" * 64, questions))
    with pytest.raises(ValueError):
        svc.db.read(lambda c: verdicts(c, s, plan.task, agg.digest, (replace(q, reason="另一事"),)))
    svc.db.write(lambda c: ending.revoke(c, s, plan.permit))
    with pytest.raises(ValueError):
        run.result()


@pytest.mark.parametrize("missing", ["coverage", "item"])
def test_case_E03_missing_or_duplicate_no_final_receipt(approved, missing):
    setup_review(approved, INTENT, [])
    send(approved, 1, "independent")

    def damage(data):
        if missing == "coverage":
            data["覆盖"] = []
        else:
            data["逐项裁定"].append(data["逐项裁定"][0])

    with pytest.raises(DispatchError, match="schema_error"):
        send(approved, 2, "compare", adapt=damage)
    with pytest.raises(ValueError):
        audit(approved).result()
    svc = approved[1][1]
    assert not svc.db.read(
        lambda c: c.execute("SELECT 1 FROM receipts WHERE operation='candidate_review'").fetchone()
    )


def test_case_E03_late_disclosure_resets_comparison_without_leaking_answers(approved, monkeypatch):
    from novel.verify.review import materials

    setup_review(approved, DONE)
    # Simulate an initially ordinary chapter at the risk classifier boundary.
    monkeypatch.setattr(materials, "risk", lambda *args, **kw: False)
    send(approved, 1, "compare", adapt=lambda obj: obj.update(重大首次披露=True))
    with pytest.raises(ValueError, match="review_pending"):
        audit(approved).result()
    send(approved, 2, "independent")
    send(approved, 3, "compare")
    assert audit(approved).result().passed


def test_case_E03_rescan_retires_a_duplicate_caused_by_a_false_event(approved):
    from novel.verify import overlap, review

    agg = setup_review(approved, INTENT + DONE, [item(INTENT), item(DONE)])
    questions = tuple(q for q in overlap.scan(agg.candidate.version, agg.changes) if not q.retained)
    assert len(questions) == 1
    send(approved, 1, "independent", questions=questions)
    send(approved, 2, "compare", withdraw=1, questions=questions)
    send(approved, 3, "compare", questions=questions)
    report = audit(approved, questions=questions).result()
    assert report.passed and not report.questions and not report.decisions
    assert [x.source.quote for x in report.aggregate.changes] == [DONE]
    _, (_, svc, store, _), snapshot, plan = approved
    assert svc.db.read(lambda c: review.assessed(c, store, snapshot, plan.task)) == report.aggregate
