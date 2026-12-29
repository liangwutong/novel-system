"""Compile the exact authorized probes without access to the real transport."""

from dataclasses import replace

import pytest

from novel.bootstrap.config import Endpoint, GatewayConfig
from novel.bootstrap.flash import ACCOUNT, ENDPOINT
from novel.core.runtime import Scope
from novel.gateway.dispatch.authority import Authority, Denied
from novel.gateway.profiles.probes import synthetic
from novel.gateway.providers import compile_request
from novel.prompts.compile import compile_prompt

pytestmark = pytest.mark.offline


@pytest.mark.parametrize("n,thinking", [(1, "off"), (2, "high")])
def test_case_T10_flash_exact_probe(n, thinking):
    from ops.flash import build, permit_block

    scope = Scope("live", "live:uid:501", "a" * 64)
    job = build(scope, n)
    assert synthetic(job) and job.profile.route.reasoning == thinking
    assert job.profile.route.model == "deepseek-flash" and job.profile.account == ACCOUNT
    assert job.profile.endpoint == ENDPOINT and job.profile.purpose == "probe"
    assert "announced" in job.profile.body and '"snapshot":false' in job.profile.body
    template = compile_prompt(
        job.request,
        job.schema.key,
        job.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=0,
        moment=0,
        output_format=job.schema.output_format,
        route=job.profile.route,
    )
    wire = compile_request(
        GatewayConfig(
            "live:uid:501:gateway",
            False,
            ("probe",),
            (Endpoint("deepseek", ENDPOINT, job.profile.credential_ref),),
        ),
        template,
        stream=False,
    )
    assert wire.input_bound <= 12000 and wire.route.max_output <= 16000
    assert wire.url == ENDPOINT + "/chat/completions"
    auth = Authority(permit_block(job, "c" * 64))
    assert auth.check(job.request, template)
    changed = replace(job, blocks=(replace(job.blocks[0], text="未获许可"), *job.blocks[1:]))
    assert not synthetic(changed)
    other = compile_prompt(
        job.request,
        job.schema.key,
        changed.blocks,
        receiver=job.receiver,
        purpose=job.purpose,
        cutoff=0,
        moment=0,
        output_format=job.schema.output_format,
    )
    with pytest.raises(Denied):
        auth.check(job.request, other)
