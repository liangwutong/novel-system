"""T11 commit fence. B04 can still contain original data after its permission changes."""

from dataclasses import replace

import pytest

from tests.test_gateway_approval import A, B, review
from tests.test_gateway_approval import setup as setup

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]


def test_case_T11_review_fence_checks_the_original_material_as_well_as_repair(setup):
    env = setup("single")
    gateway, approvals, _, pins, _ = env
    job = review(env, A).job
    ((target, packet),) = job.review_items
    # Isolate the transactional check using two already compiled sets of premises.
    source = gateway.prepare_target(replace(target, blocks=B.blocks))
    with_source = replace(job, review_items=((target, replace(packet, original=source)),))

    def check(current):
        approvals.db.read(
            lambda c: approvals.confirm_review(
                current, gateway.authority, committing=True, connection=c
            )
        )

    check(with_source)
    pins[(target.receiver.role, B.blocks[0].source)] = None
    check(job)
    with pytest.raises(PermissionError):
        check(with_source)
