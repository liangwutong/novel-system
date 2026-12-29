"""Only the selected attachment can be unflattened, never guessed from missing facts."""

import json
from typing import Annotated, Literal

import pytest
from pydantic import Field

from novel.gateway.schema import Repair, Reply, ReplyError, ReplySchema, StrictModel
from novel.prompts import RoundKey
from novel.prompts.routes import compatibility
from tests.test_schema import good, prompt

pytestmark = pytest.mark.offline


class Person(StrictModel):
    身份: str
    称呼: str


class Thing(StrictModel):
    持有人: str


class Alias(StrictModel):
    类型: Literal["人物"]
    附项: Person = Field(json_schema_extra={"repair_wrap": True})


class Item(StrictModel):
    类型: Literal["物件"]
    附项: Thing = Field(json_schema_extra={"repair_wrap": True})


class Answer(StrictModel):
    变化: list[Annotated[Alias | Item, Field(discriminator="类型")]]


def respond(**fields):
    return Reply(json.dumps({"变化": [fields]}, ensure_ascii=False), "stop")


def test_case_T03_preserve_each_selected_object_and_wrap_losslessly_once():
    schema = ReplySchema(RoundKey("V01"), Answer)
    request = prompt(schema)
    with compatibility():
        native = ReplySchema(RoundKey("V01"), Answer)
    output = json.loads(native.output_format)["schema"]["properties"]["变化"]["items"]
    choices = output["properties"]["附项"]["anyOf"]
    assert [c["required"] for c in choices] == [["身份", "称呼"], ["持有人"]]
    assert "repair_wrap" not in schema.output_format
    item = respond(类型="物件", 附项={"持有人": "沈禾"})
    assert schema.receive(request, item, check=good).value.变化[0].附项.持有人 == "沈禾"
    original = respond(类型="物件", 持有人="沈禾")

    def fix():
        return schema.receive(request, original, check=good)

    result = fix()
    assert isinstance(result, Repair) and "变化[1].附项" in result.prompt.user
    assert (
        result.receive(item, approved=result.prompt.fingerprint, check=good).value.变化[0].类型
        == "物件"
    )
    with pytest.raises(ReplyError, match="changed_answer"):
        fix().receive(
            respond(类型="物件", 附项={"持有人": "许川"}),
            approved=result.prompt.fingerprint,
            check=good,
        )
    for missing in (
        respond(类型="物件"),
        respond(类型="人物", 身份="东家"),
        respond(类型="人物", 附项={"持有人": "许川"}),
        respond(类型="物件", 持有人="沈禾", 附项={"持有人": "许川"}),
    ):
        with pytest.raises(ReplyError):
            schema.receive(request, missing, check=good)
    with pytest.raises(ReplyError, match="semantic_rejection"):
        schema.receive(request, original, check=lambda _: False)
