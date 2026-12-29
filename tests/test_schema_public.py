import json
from typing import Literal

import pytest

from novel.prompts import RoundKey
from tests.test_schema import api as api
from tests.test_schema import good, prompt

pytestmark = pytest.mark.offline


def test_case_T03_mutually_exclusive_assignment_and_missing(api):
    class Assignment(api.StrictModel):
        给主笔的任务: str

    class Missing(api.StrictModel):
        材料不足: Literal[True]
        缺项: list[str]

    spec = api.ReplySchema(RoundKey("P08"), (Assignment, Missing), selector=None)
    compiled = prompt(spec)
    valid = [dict(给主笔的任务="接回册子。"), dict(材料不足=True, 缺项=["称谓"])]

    def take(value):
        return spec.receive(
            compiled, api.Reply(json.dumps(value), "stop"), check=good
        ).value.model_dump()

    assert list(map(take, valid)) == valid
    for bad in (valid[0] | valid[1], {}, {"材料不足": True}, dict(valid[1], 材料不足=False)):
        with pytest.raises(api.ReplyError):
            take(bad)
    with pytest.raises(api.ReplyError):
        api.ReplySchema(RoundKey("P08"), (Assignment, Assignment), selector=None)
