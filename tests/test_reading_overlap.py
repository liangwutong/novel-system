"""N08. A reading referral neither replaces nor broadens an earlier C08 question set."""

from novel.verify import overlap, review
from tests import test_reading_flow as read
from tests.test_reading_flow import approved as approved
from tests.test_reading_flow import assigned as assigned
from tests.test_reading_flow import base as base
from tests.test_reading_flow import comparison_for as comparison_for
from tests.test_reading_flow import fixture as fixture
from tests.test_reading_flow import library as library
from tests.test_reading_flow import opened as opened
from tests.test_reading_flow import planned as planned
from tests.test_reading_flow import ready as ready
from tests.test_reading_flow import released as released
from tests.test_reading_flow import source as source

pytestmark = read.pytestmark


def test_case_N08_original_overlap_remains_proven_after_a_second_reading(approved, library):
    from novel.verify.reading import runner

    state = approved[1]
    sound = "桥下传来两声木船撞击石桩的响动。"
    text = sound + read.OLD + "又过了半刻，" + sound
    read.flow.setup_review(approved, text, [read.evidence(read.OLD)])
    audit = read.flow.audit(approved)

    def decide(n):
        packet = audit.packet(n)
        data = read.flow.samples.comparison(packet)
        if n == 1:
            data["逐项裁定"][0].update(阅读疑点="指代", 理由="或误认查船者。")
        else:
            assert len([item for item in packet.issues if item.question]) == 2
        frozen = audit.gateway.prepare(audit.job(n)).frozen
        replay, gw = read.draft.transport(state, n, frozen, data)
        read.flow.audit(approved, gw).execute(n)
        replay.finish()
        return audit.result()

    assert audit.schedule() == (1,)
    original = decide(1)
    assert original.passed and len(original.questions) == 1

    def checked():
        probe = read.terminal.compare.run(overlap, approved, library, effective=review.assessed)
        pending = probe.run()
        assert pending.status == "verify" and pending.questions == original.questions
        item = probe.resolve(pending, review.overlap_verdicts(state[2]))
        assert item.passed and probe.confirm(item)
        return probe, item

    before = checked()
    read.send(approved, before, "W01", read.draft.PASS)
    read.send(
        approved,
        before,
        "W06",
        dict(决定="转核验", 原句=read.request()["原句"], 疑点="谁查清了船号？"),
    )
    service = read.draft.prepare(approved)
    assert runner.run(service, *before, audit, None, None) is None
    assert audit.schedule() == (2,)
    renewed = decide(2)
    assert (
        renewed.passed
        and renewed.aggregate == original.aggregate
        and renewed.receipt != original.receipt
    )
    after = checked()
    assert after[1].digest == before[1].digest
    assert runner.run(service, *after, audit, None, None) == after


def test_case_N08_reading_changes_extraction_and_needs_a_new_comparison(approved, library):
    prior = read.issue(approved, library)
    read.send(
        approved,
        prior,
        "W06",
        dict(决定="转核验", 原句=read.request()["原句"], 疑点="这次查验真的已经完成吗？"),
    )
    audit = read.flow.audit(approved)
    assert audit.recheck_reading() == (2,)

    def decide(step, withdraw):
        packet = audit.packet(step)
        assert any(i.kind == "阅读事实" for i in packet.issues)
        data = read.flow.samples.comparison(packet, withdraw=withdraw)
        call = audit.gateway.prepare(audit.job(step)).frozen
        replay, gw = read.draft.transport(approved[1], step, call, data)
        read.flow.audit(approved, gw).execute(step)
        replay.finish()

    decide(2, 1)
    assert audit.schedule() == (3,)
    decide(3, None)
    fresh = audit.result()
    assert fresh.aggregate.digest != prior[1].extract
    assert not prior[0].confirm(prior[1])
    new_task = fresh.aggregate.candidate.comparison_task
    assert new_task != prior[1].candidate.comparison_task
    for _ in range(2):
        worker = read.terminal.compare.run(overlap, approved, library, effective=review.assessed)
        result = worker.run()
        assert result.candidate.comparison_task == new_task
        assert result.passed and worker.confirm(result)
