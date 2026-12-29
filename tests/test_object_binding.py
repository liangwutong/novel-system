"""Both probes are independent executions with different source bytes."""

from dataclasses import replace

import pytest

from novel.core.runtime import Scope
from novel.gateway.profiles.probes import synthetic
from ops.flash_objects import build

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("case", ["audit_a", "audit_b"])
def test_case_Q03_isolated_input(case):
    scope = Scope("live", "live:uid:501", "b" * 64)
    job = build(scope, case)
    other = build(scope, "audit_a" if case == "audit_b" else "audit_b")
    assert synthetic(job)
    assert job.request.book_id != other.request.book_id
    assert job.profile.template == other.profile.template
    assert not synthetic(replace(job, blocks=other.blocks))
    assert not synthetic(replace(job, blocks=(*job.blocks, job.blocks[-1])))
    assert not synthetic(replace(job, request=other.request))
