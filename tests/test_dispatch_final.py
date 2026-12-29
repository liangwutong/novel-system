"""T05. F04/F05 may read private book material on its review route only."""

from dataclasses import replace

import pytest

from novel.gateway.dispatch import DispatchError, Job
from novel.gateway.schema import ReplySchema, StrictModel
from novel.prompts import RoundKey, load_registry
from tests.test_gateway_approval import REVIEWER, block, request
from tests.test_gateway_approval import setup as setup

pytestmark = pytest.mark.offline


class Outcome(StrictModel):
    通过: bool


@pytest.mark.parametrize("card", ["F04", "F05"])
def test_case_T05_final_checks_are_book_only_structured_reads(setup, card):
    gw, *_ = setup("single")
    key = RoundKey(card)
    schema = ReplySchema(key, Outcome)
    blocks = tuple(
        block(s, "本书资料", i) for i, s in enumerate(load_registry().rounds[key].required, 1)
    )
    job = Job(request(2), schema, blocks, replace(REVIEWER, role=card), "review", "沈禾", 0, 0)
    packet = gw.prepare(job)
    assert packet.compiled.template.key == key and not packet.compiled.tools
    for changes in (
        dict(tools=("查本书",)),
        dict(external=object()),
        dict(purpose="writer"),
        dict(stream=True),
    ):
        with pytest.raises(DispatchError):
            gw.prepare(replace(job, **changes))
