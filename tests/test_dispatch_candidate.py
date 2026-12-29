"""T05. Candidate extraction has no live escalation, tools or implicit writer approval."""

from dataclasses import replace

import pytest

from novel.core.material import RecordRef
from novel.gateway.dispatch import DispatchError
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import Extract

pytestmark = pytest.mark.offline


def test_case_T05_candidate_read_has_no_writer_correction_or_tools(run):
    create, _, svc, _ = run
    gw, base, _, _, _ = create("I01")
    key = RoundKey("V01")
    job = replace(
        base,
        schema=ReplySchema(key, Extract),
        receiver=replace(base.receiver, role="V01"),
        blocks=tuple(
            Block(s, "候选原文", RecordRef(svc.book, "草稿", i, 1))
            for i, s in enumerate(load_registry().rounds[key].required, 1)
        ),
    )
    packet = gw.prepare(job)
    assert not packet.compiled.tools
    with pytest.raises(DispatchError, match="repair_scope"):
        gw.corrected(job, expected=packet.frozen.fingerprint, check=lambda _: True)
    for patch in (
        dict(tools=("查本书",)),
        dict(external=object()),
        dict(purpose="writer"),
        dict(repair_of=1, attempt=2),
    ):
        with pytest.raises(DispatchError):
            gw.prepare(replace(job, **patch))
