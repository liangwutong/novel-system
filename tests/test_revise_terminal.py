"""The final review can narrow a public patch without replacing the ordinary verdict."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from novel.verify import overlap, review
from tests import test_revise_flow as repair
from tests.test_revise_flow import approved as approved
from tests.test_revise_flow import assigned as assigned
from tests.test_revise_flow import base as base
from tests.test_revise_flow import comparison_for as comparison_for
from tests.test_revise_flow import end as end
from tests.test_revise_flow import fixture as fixture
from tests.test_revise_flow import library as library
from tests.test_revise_flow import opened as opened
from tests.test_revise_flow import planned as planned
from tests.test_revise_flow import ready as ready
from tests.test_revise_flow import released as released
from tests.test_revise_flow import source as source

pytestmark = pytest.mark.offline


def test_case_E05_terminal_fence_only_after_ordinary_pass(approved, library):
    from novel.verify.revise import Revision

    worker, verdict = repair.judged(approved, library)
    terminal = SimpleNamespace(fence=lambda c: pytest.fail("ordinary repair still pending"))
    with pytest.raises(ValueError, match="terminal_needs_pass"):
        Revision(repair.prepare(approved), worker, verdict, terminal=terminal).schedule()


def test_case_E05_terminal_binding_projects_only_known_assignment(approved, library):
    from novel.verify.revise import Revision, patch

    flow = repair.flow
    flow.setup_review(approved, flow.DONE)
    flow.send(approved, 1, "independent")
    flow.send(approved, 2, "compare")
    ordinary = flow.audit(approved).result()
    worker = repair.compare.run(overlap, approved, library, effective=review.assessed)
    verdict = worker.run()
    assert ordinary.passed and not ordinary.repairs and verdict.passed
    release = repair.prepare(approved)
    with pytest.raises(ValueError, match="no_repair"):
        Revision(release, worker, verdict).schedule()

    # This test probes the read-only port. Only E07 can issue the real receipt.
    secret = "暗线未回收的真相"
    result = SimpleNamespace(
        status="revision",
        digest="d" * 64,
        receipt=ordinary.receipt + 100,
        ordinary=ordinary.digest,
        overlap=verdict.digest,
        candidate=verdict.candidate,
        responsibilities=(1,),
        hard_targets=("委托3",),
        gap=secret,
    )
    terminal = SimpleNamespace(fence=lambda c: result)
    run = Revision(release, worker, verdict, terminal=terminal)
    decision, _, original = run._basis()
    area = patch.prepare(decision, verdict, original.scene, turn=1)
    message = "".join(b.text for b in area.blocks())
    assert decision.receipt == result.receipt and decision.digest == result.digest
    assert area.original.quote == flow.DONE and area.hard_targets == ("委托3",)
    assert original.scene.required in message and secret not in message and "委托3" not in message
    for key, wrong in (
        ("ordinary", "e" * 64),
        ("overlap", "f" * 64),
        ("status", "passed"),
        ("candidate", replace(verdict.candidate, revision=91)),
        ("responsibilities", (1, 3)),
        ("responsibilities", ()),
    ):
        previous = getattr(result, key)
        setattr(result, key, wrong)
        with pytest.raises(ValueError):
            run.schedule()
        setattr(result, key, previous)
    assert flow.audit(approved).result() == ordinary
    assert run.status() == "new"
