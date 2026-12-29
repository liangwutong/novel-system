"""I01 and its targeted reread share one field contract with memory publication."""

import json

import pytest

from novel.book.extract import Extract
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey
from novel.prompts.routes import ARGON, FLASH, flash_replay, model_plan

pytestmark = pytest.mark.offline


def _check_meanings(content, disclosure):
    for key in ("听闻", "采信", "存疑", "否认", "授权", "行使", "持有", "隶属", "承诺"):
        assert key in content["动作"]
    assert "授权人" in content["说者"]
    assert "获权" in content["原称"]
    assert "转授" in content["条件"]
    assert "公开" in disclosure


def test_case_D02_typed_opening_actions_are_separate_in_actual_provider_schema():
    with model_plan("gemini"):
        reply = ReplySchema(RoundKey("I01"), Extract)
    assert (reply.route.provider, reply.route.model) == ("google", ARGON)
    schema = json.loads(reply.output_format)
    fields = schema["properties"]["条目"]["items"]["properties"]
    content = fields["原称与内容"]["properties"]
    disclosure = fields["谁知情与何时能公开"]["properties"]["公开时点"]
    _check_meanings(
        {key: field.get("description") for key, field in content.items()},
        disclosure["description"],
    )


@pytest.mark.parametrize("scope", [model_plan("deepseek"), flash_replay()])
def test_case_D02_flash_opening_example_has_identical_meanings(scope):
    with scope:
        reply = ReplySchema(RoundKey("I01"), Extract)
    assert reply.route.model == FLASH
    fields = json.loads(reply.output_format)["示例"]["条目"][0]
    _check_meanings(fields["原称与内容"], fields["谁知情与何时能公开"]["公开时点"])
