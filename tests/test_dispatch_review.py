"""T05. V02 may read private book material on its review route only."""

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


@pytest.mark.parametrize("mode", ["independent", "compare"])
def test_case_T05_review_reads_only_this_book_without_tools(setup, mode):
    gw, *_ = setup("single")
    key = RoundKey("V02", mode)
    schema = ReplySchema(key, Outcome)
    blocks = tuple(
        block(s, "本书资料", i) for i, s in enumerate(load_registry().rounds[key].required, 1)
    )
    job = Job(request(2), schema, blocks, replace(REVIEWER, role="V02"), "review", "沈禾", 0, 0)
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
