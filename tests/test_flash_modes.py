"""Q01. Different mode, same two synthetic messages, no transport."""

import json

import pytest

from novel.bootstrap.config import Endpoint, GatewayConfig
from novel.bootstrap.flash import ENDPOINT
from novel.core.runtime import Scope
from novel.gateway.profiles.probes import synthetic
from novel.gateway.providers import compile_request
from novel.prompts.compile import compile_prompt
from ops.flash_modes import stream_job

pytestmark = pytest.mark.offline


def test_case_Q01_stream_modes_do_not_share_receipts():
    scope = Scope("live", "live:uid:501", "f" * 64)
    a, b = (stream_job(scope, n) for n in (1, 2))
    assert a.blocks == b.blocks and a.request.task_id != b.request.task_id
    assert a.profile.slot != b.profile.slot and a.profile.mode != b.profile.mode
    bodies = []
    for job in (a, b):
        assert job.stream and synthetic(job)
        packet = compile_prompt(
            job.request,
            job.schema.key,
            job.blocks,
            receiver=job.receiver,
            purpose="probe",
            cutoff=0,
            moment=0,
            route=job.profile.route,
        )
        cfg = GatewayConfig(
            "live:uid:501:gateway",
            False,
            ("probe",),
            (Endpoint("deepseek", ENDPOINT, job.profile.credential_ref),),
        )
        wire = compile_request(cfg, packet, stream=True)
        actual = json.loads(wire.body)
        assert actual["stream"] and "response_format" not in actual and "tools" not in actual
        assert actual["model"] == "deepseek-flash"
        bodies.append(actual)
    assert bodies[0]["messages"] == bodies[1]["messages"]
    assert bodies[0]["thinking"] == {"type": "disabled"} and bodies[0]["temperature"] == 1.0
    assert bodies[1]["thinking"] == {"type": "enabled"} and "temperature" not in bodies[1]
    assert bodies[1]["reasoning_effort"] == "high"
