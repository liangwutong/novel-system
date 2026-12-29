"""E07. Full closing path through the ordinary reader, originality, title and F04."""

from dataclasses import replace

import pytest

from novel.core.rights import Receiver
from novel.planning import ending as permits
from novel.verify import overlap, review, titles
from tests import test_candidate_overlap as compare
from tests import test_review_flow as flow
from tests import test_titles as title
from tests.test_candidate_overlap import approved as approved
from tests.test_candidate_overlap import assigned as assigned
from tests.test_candidate_overlap import base as base
from tests.test_candidate_overlap import comparison_for as comparison_for
from tests.test_candidate_overlap import fixture as fixture
from tests.test_candidate_overlap import library as library
from tests.test_candidate_overlap import opened as opened
from tests.test_candidate_overlap import planned as planned
from tests.test_candidate_overlap import ready as ready
from tests.test_candidate_overlap import released as released
from tests.test_candidate_overlap import source as source

closing = compare.end
pytestmark = pytest.mark.offline
WHO = Receiver("F04", "deepseek", "cn", 0, False, False)


def named(case, snapshot, sha=None):
    request = titles, case, snapshot
    rule = title.policy(request, "序号")
    worker, _ = title.session(request, rule, sha)
    return worker.result()


@pytest.fixture
def end(closing):
    _, case, _, s, _ = closing
    assert named(case, s).kind == "volume"
    return closing


def ordinary(approved, library, line=flow.DONE, events=None):
    _, case, s, _ = approved
    a = flow.setup_review(approved, line, events)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    audit = flow.audit(approved).result()
    probe = compare.run(overlap, approved, library, effective=review.assessed)
    result = probe.run()
    assert result.passed
    heading = named(case, s, a.candidate.version.text.sha256)
    return audit, probe, result, heading


def worker(approved, checks, gw=None):
    from novel.verify.ending import Terminal

    return Terminal(gw or flow.pickup.prepare(approved).gateway, WHO, *checks[1:])


def send(approved, checks, status="passed"):
    from tests.test_terminal_protocol import answer

    terminal = worker(approved, checks)
    assert terminal.schedule() == "F04" and terminal.schedule() == "F04"
    job = terminal.job()
    assert job.schema.key.card == "F04" and not job.tools and not job.external
    assert tuple(dict.fromkeys(b.slot for b in job.blocks)) == (
        "终章许可",
        "委托",
        "兑现证据",
        "承诺",
        "终章候选",
        "实际规模",
    )
    frozen = terminal.gateway.prepare(job)
    assert "沈禾须亲手" in frozen.compiled.user and checks[2].candidate.text in frozen.compiled.user
    reply = answer(terminal.packet(), status)
    replay, client = flow.pickup.transport(approved[1], job.step, frozen.frozen, reply)
    current = worker(approved, checks, client)
    result = current.execute()
    replay.finish()
    assert result.status == status
    return result


@pytest.mark.parametrize(
    "line", [flow.INTENT, "许川接过船夫代沈禾转交的原账册。", "沈禾亲手把账册副本递给了许川。"]
)
def test_case_E07_ordinary_rejects_before_f04(approved, library, line):
    checks = ordinary(approved, library, line, [])
    assert checks[0].status == "revision"
    with pytest.raises(ValueError, match="ordinary"):
        worker(approved, checks).schedule()
    assert not approved[1][1].db.read(
        lambda c: c.execute("SELECT 1 FROM terminal_reviews").fetchone()
    )


def test_case_E07_same_receipt_exact_candidate_same_live_permission(approved, library):
    _, (_, svc, _, _), s, plan = approved
    checks = ordinary(approved, library)
    assert checks[0].passed
    with pytest.raises(ValueError):
        worker(approved, (*checks[:3], replace(checks[3], candidate="f" * 64))).schedule()
    result = send(approved, checks)
    t = worker(approved, checks)
    assert t.schedule() == "passed" and t.result() == t.execute() == result
    assert result.receipt and result.passed and result.permit == plan.permit
    assert svc.db.read(t.fence) == result
    assert svc.db.read(lambda c: permits.active(c, s, plan.permit))
    assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
    library.outage = True
    with pytest.raises(ValueError):
        t.result()
    library.outage = False
    check = checks[2]
    other = replace(check.candidate, text=check.candidate.text.replace("原", "副"))
    with pytest.raises(ValueError):
        worker(
            approved, (checks[0], checks[1], replace(check, candidate=other), checks[3])
        ).result()
    svc.db.write(lambda c: c.execute("UPDATE terminal_reviews SET digest=?", ("b" * 64,)).rowcount)
    with pytest.raises(ValueError):
        t.result()


@pytest.mark.parametrize("outcome", ["replan", "evidence", "revision"])
def test_case_E07_failed_final_does_not_authorize_lock(approved, library, outcome):
    _, (_, svc, _, _), s, plan = approved
    checks = ordinary(approved, library)
    result = send(approved, checks, outcome)
    assert not result.passed
    t = worker(approved, checks)
    if outcome == "replan":
        with pytest.raises(ValueError):
            svc.db.read(lambda c: permits.active(c, s, plan.permit))
        assert t.schedule() == "replan"
        assert t.withdrawal() == result.decision
    else:
        assert svc.db.read(lambda c: permits.active(c, s, plan.permit))
        assert t.result() == result
    if outcome == "evidence":
        assert t.supplement() == "F04"
        assert not svc.db.read(lambda c: c.execute("SELECT 1 FROM chapters").fetchone())
        answered = send(approved, checks)
        assert answered.passed and answered.digest != result.digest
        assert worker(approved, checks).result() == answered
        with pytest.raises(ValueError):
            t.supplement()
    if outcome == "revision":
        from novel.verify.revise import Revision

        release = flow.pickup.prepare(approved)
        with pytest.raises(ValueError, match="no_repair"):
            Revision(release, *checks[1:3]).schedule()
        run = Revision(release, *checks[1:3], terminal=t)
        assert run.schedule() == "W01"
        assert run.job().schema.key.card == "W01"
        from tests.test_draft import PASS, prepare, transport
        from tests.test_revise_writer import tape

        req = run.job()
        replay, _ = transport(approved[1], req.step, release.gateway.prepare(req).frozen, PASS)
        Revision(prepare(approved, replay), *checks[1:3], terminal=t).execute()
        replay.finish()
        assert run.status() == "V04"
        actual = release.writing.prepare(run.job())
        text = "沈禾把原账册交到了许川手里，许川当面接过。"
        replay = tape(approved, actual, text)
        Revision(prepare(approved, replay), *checks[1:3], terminal=t).execute()
        replay.finish()
        assert run.execute().text == text
        with pytest.raises(ValueError):
            t.result()


def test_case_E07_permit_revoked_while_waiting(approved, library):
    _, (_, svc, _, _), s, plan = approved
    checks = ordinary(approved, library)
    t = worker(approved, checks)
    assert t.schedule() == "F04"
    svc.db.write(lambda c: permits.revoke(c, s, plan.permit))
    with pytest.raises(ValueError):
        t.execute()
    assert not svc.db.read(
        lambda c: c.execute(
            "SELECT 1 FROM task_calls JOIN terminal_reviews USING(book_id,task_id)"
        ).fetchone()
    )


def test_case_E07_receipt_recovers_after_verified_reply(approved, library, monkeypatch):
    checks = ordinary(approved, library)
    t = worker(approved, checks)
    committer = type(t.gateway.committer)
    original = committer.apply

    def crash(self, operation, *args, **kwargs):
        if operation == "terminal_review":
            raise RuntimeError("before_seal")
        return original(self, operation, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(committer, "apply", crash)
        with pytest.raises(RuntimeError, match="before_seal"):
            send(approved, checks)
    assert t.schedule() == "seal"
    s = approved[1][1]

    def corrupted(c):
        c.execute("""UPDATE dispatch_replies SET content=content||' '
              WHERE task_id IN (SELECT task_id FROM terminal_reviews)""")
        t.fence(c)

    with pytest.raises(ValueError, match="corrupt_reply"):
        s.db.write(corrupted)
    # The completed model task must be reused. Only the local seal is awaiting its lease.
    approved[1][3].seconds += 91
    assert t.execute().passed
    assert (
        s.db.read(
            lambda c: c.execute(
                "SELECT count(*) FROM task_calls JOIN terminal_reviews USING(book_id,task_id)"
            ).fetchone()[0]
        )
        == 1
    )


def test_case_E07_evidence_reread_cannot_loop(approved, library):
    checks = ordinary(approved, library)
    first = send(approved, checks, "evidence")
    t = worker(approved, checks)
    assert t.schedule() == "evidence" and t.supplement() == "F04"
    second = send(approved, checks, "evidence")
    assert second.receipt != first.receipt and t.schedule() == "awaiting_evidence"
    with pytest.raises(ValueError, match="already_supplemented"):
        t.supplement()
