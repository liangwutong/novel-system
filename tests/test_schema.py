"""T03. Synthetic postconditions, real T01 routing, T02 messages and B04 rebuild."""

import json
from typing import Annotated, Literal

import pytest
from pydantic import Field

from novel.core.material import RecordRef, Request, Versions
from novel.core.rights import Receiver
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import Block, Budget, compile_prompt

pytestmark = pytest.mark.offline


@pytest.fixture
def api():
    from novel.gateway import schema

    return schema


@pytest.fixture
def cases(api):
    class Evidence(api.StrictModel):
        段号: int = Field(ge=1)
        引句: str = Field(description="引文原句", min_length=1)

    class Confirm(api.StrictModel):
        决定: Literal["确认"]
        题号: int
        已核: bool
        条目: list[Evidence]

    class Pause(api.StrictModel):
        决定: Literal["暂停"]

    return Confirm, Pause


@pytest.fixture
def action(api, archived_plan):
    class Continue(api.StrictModel):
        决定: Literal["继续"]

    class Read(api.StrictModel):
        决定: Literal["回读原段"]
        目标问题号: str
        用途: str

    return api.ReplySchema(RoundKey("B03", "P05"), (Continue, Read), nullable=True)


def prompt(schema, tools=()):
    key = schema.key
    registry = load_registry()
    spec = registry.rounds[key]
    request = Request("书一", "批次", 1, "受理", Versions("书一", "快照", 1, 0, 1, 1, 1, 1, 1), {})
    items = tuple(
        Block(s, "获准内容", RecordRef("书一", "材料", i, 1))
        for i, s in enumerate(spec.required, 1)
        if s != "操作"
    )
    return compile_prompt(
        request,
        key,
        items,
        receiver=Receiver(key.card, spec.route.provider, "cn", 0, False, False),
        purpose="核验",
        cutoff=0,
        moment=0,
        tools=tools,
        output_format=schema.output_format,
    )


def good(_):
    return True


VALID = '{"决定":"确认","题号":2,"已核":true,"条目":[{"段号":1,"引句":"原段"}]}'
READ = '{"决定":"回读原段","目标问题号":"甲","用途":"确认称谓"}'
CARRY = '{"决定":"继续","目标问题号":null,"用途":null}'


@pytest.mark.usefixtures("archived_plan")
def test_case_T03_same_definition_native_local_object_example(api, cases):
    qwen = api.ReplySchema(RoundKey("P05"), cases)
    wire = json.loads(qwen.output_format)
    assert wire["schema"]["additionalProperties"] is False
    assert list(wire["schema"]["properties"]) == ["决定", "题号", "已核", "条目"]
    result = qwen.receive(prompt(qwen), api.Reply(VALID, "stop"), check=good)
    assert result.kind == "work" and isinstance(result.value, cases[0])
    assert result.value.条目[0].引句 == "原段"
    deep = api.ReplySchema(RoundKey("V02"), cases)
    sample = json.loads(deep.output_format)
    assert list(sample["示例"]) == ["决定", "题号", "已核", "条目"]
    assert sample["示例"]["条目"] == [{"段号": 1, "引句": "引文原句"}]
    assert sample["分支"]["暂停"]["必填项"] == {"决定": "字符串"}
    q = prompt(deep)
    assert q.system.endswith(q.template.object_clause + "\n" + deep.output_format)
    assert deep.receive(q, api.Reply(VALID, "stop"), check=good).value == result.value
    with pytest.raises(api.ReplyError):
        deep.receive(prompt(qwen), api.Reply(VALID, "stop"), check=good)
    with pytest.raises(api.ReplyError):
        api.ReplySchema(RoundKey("V02"), cases, nullable=True)


def test_case_T03_strict_json_never_repairs_unsafe_objects(api, cases):
    schema = api.ReplySchema(RoundKey("V02"), cases)
    q = prompt(schema)
    for raw, stage in (
        (VALID.replace('"段号":1', '"段号":2,"段号":1'), "response"),
        (VALID + VALID, "response"),
        (VALID.replace("true", "NaN"), "response"),
        (VALID.replace("true", "1"), "schema"),
        (VALID.replace('"题号":2', '"题号":"2"'), "schema"),
        (VALID.replace('"段号":1', '"段号":true'), "schema"),
        (VALID.replace('"段号":1', '"段号":0'), "schema"),
        (VALID.replace('"引句"', '"越权"'), "schema"),
        (VALID.replace('"题号":2,', ""), "schema"),
        (VALID.replace('"确认"', '["确认","暂停"]'), "schema"),
        ('{"决定":"暂停","条目":null}', "schema"),
    ):
        with pytest.raises(api.ReplyError) as error:
            schema.receive(q, api.Reply(raw, "stop"), check=good)
        assert error.value.stage == stage and "原段" not in str(error.value)
    with pytest.raises(api.ReplyError) as error:
        schema.receive(q, api.Reply(VALID, "stop"), check=lambda value: value.题号 == 1)
    assert error.value.stage == "semantic"


def test_case_T03_one_decision_only_and_null_placeholders(api, action):
    q = prompt(action, ("回读原段",))
    wire = json.loads(action.output_format)
    assert wire["strict"] is True
    assert wire["schema"]["required"] == ["决定", "目标问题号", "用途"]
    no = action.receive(q, api.Reply(CARRY, "stop"), check=good)
    assert no.value.model_dump() == {"决定": "继续"}
    yes = action.receive(q, api.Reply(READ, "stop"), check=good)
    assert (yes.kind, yes.choice) == ("decision", "回读原段")
    for bad in (
        CARRY.replace("null", '"越权"', 1),
        '{"决定":"继续"}',
        READ.replace('"甲"', "null"),
    ):
        with pytest.raises(api.ReplyError) as error:
            action.receive(q, api.Reply(bad, "stop"), check=good)
        assert error.value.stage == "adapter"
    with pytest.raises(api.ReplyError):
        action.receive(prompt(action), api.Reply(READ, "stop"), check=good)
    with pytest.raises(api.ReplyError):
        action.receive(
            q, api.Reply(READ.replace('"甲"', '"乙"'), "stop"), check=lambda v: v.目标问题号 == "甲"
        )


def test_case_T03_text_and_transport_failures_never_become_actions(api):
    text = api.ReplySchema(RoundKey("W04"))
    q = prompt(text)
    body = "「去查。」\r\n\n屋里没人动。"
    answer = text.receive(q, api.Reply(body, "stop"), check=good)
    assert answer.kind == "text" and answer.value == body and answer.choice is None
    for reply, reason in (
        (api.Reply(body, "length"), "truncated"),
        (api.Reply("", "stop", refusal=True), "refusal"),
        (api.Reply(body, "tool_calls", tool_calls=("操作",)), "mixed"),
        (api.Reply("", "tool_calls", tool_calls=("操作",)), "unexpected_tool"),
        (api.Reply(" \n", "stop"), "empty"),
        (api.Reply(body, "interrupted"), "unfinished"),
    ):
        with pytest.raises(api.ReplyError) as error:
            text.receive(q, reply, check=good)
        assert error.value.code == reason
    assert body not in repr(answer) and body not in repr(api.Reply(body, "stop"))


def fenced(body):
    return f"```json\n{body}\n```"


def test_case_T03_repair_reapproved_once_and_fully_revalidated(api, action):
    q = prompt(action, ("回读原段",))
    bad = api.Reply(fenced(READ), "stop")
    calls = []

    def check(value):
        calls.append(value.目标问题号)
        return value.目标问题号 == "甲"

    fix = action.receive(q, bad, check=check)
    assert isinstance(fix, api.Repair) and fix.prompt.tools == ()
    assert fix.prompt.template.parts == (*q.template.parts, "B04")
    assert fix.prompt.template.route == q.template.route and fix.prompt.receiver == q.receiver
    assert q.user in fix.prompt.user and bad.content in fix.prompt.user
    assert fix.prompt.fingerprint != q.fingerprint
    result = fix.receive(api.Reply(READ, "stop"), approved=fix.prompt.fingerprint, check=check)
    assert result.choice == "回读原段" and calls == ["甲", "甲"]
    with pytest.raises(api.ReplyError):
        fix.receive(api.Reply(READ, "stop"), approved=fix.prompt.fingerprint, check=check)
    with pytest.raises(api.ReplyError):
        action.receive(fix.prompt, bad, check=good)
    with pytest.raises(api.ReplyError):
        action.receive(q, bad, check=lambda _: False)


def test_case_T03_no_decision_or_evidence_change_even_during_repair(api, action, cases):
    q = prompt(action, ("回读原段",))
    original = api.Reply(fenced(READ), "stop")
    for corrected in (
        CARRY,
        READ.replace("甲", "乙"),
        READ.replace("确认称谓", "换题"),
        fenced(READ),
    ):
        fix = action.receive(q, original, check=good)
        with pytest.raises(api.ReplyError):
            fix.receive(api.Reply(corrected, "stop"), approved=fix.prompt.fingerprint, check=good)
    fix = action.receive(q, original, check=good)
    with pytest.raises(api.ReplyError):
        fix.receive(api.Reply(READ, "stop"), approved=q.fingerprint, check=good)
    work = api.ReplySchema(RoundKey("V02"), cases)
    fix = work.receive(prompt(work), api.Reply(fenced(VALID), "stop"), check=good)
    assert fix.prompt.system.index(load_registry().cards["B04"].text) < fix.prompt.system.index(
        fix.prompt.template.object_clause
    )
    with pytest.raises(api.ReplyError):
        fix.receive(
            api.Reply(VALID.replace("原段", "改写"), "stop"),
            approved=fix.prompt.fingerprint,
            check=good,
        )


@pytest.mark.usefixtures("archived_plan")
def test_case_T03_nested_branch_and_missing_known_empty_attachment(api):
    class Changed(api.StrictModel):
        类型: Literal["有变化"]
        引句: str

    class Empty(api.StrictModel):
        类型: Literal["无变化"]
        附项: list[int] = Field(json_schema_extra={"repair_empty": True})

    class Extract(api.StrictModel):
        条目: list[Annotated[Changed | Empty, Field(discriminator="类型")]]

    contract = api.ReplySchema(RoundKey("V01"), Extract, nullable=True)
    request = prompt(contract)
    assert "repair_empty" not in contract.output_format
    missing = '{"条目":[{"类型":"无变化","引句":null}]}'
    corrected = '{"条目":[{"类型":"无变化","引句":null,"附项":[]}]}'
    repair = contract.receive(request, api.Reply(missing, "stop"), check=good)
    assert "条目[1].附项" in repair.prompt.user
    value = repair.receive(
        api.Reply(corrected, "stop"), approved=repair.prompt.fingerprint, check=good
    )
    assert value.value.条目[0].附项 == []
    for invalid in (
        '{"条目":[{"类型":"有变化","附项":null}]}',
        '{"条目":[{"类型":"无变化","引句":"伪证"}]}',
        '{"条目":[{"类型":"其他","引句":null}]}',
    ):
        with pytest.raises(api.ReplyError):
            contract.receive(request, api.Reply(invalid, "stop"), check=good)
    with pytest.raises(api.ReplyError):
        contract.receive(request, api.Reply(missing, "stop"), check=lambda _: False)


def test_case_T03_registration_and_fresh_approval_boundaries(api, cases):
    class Bad(api.StrictModel):
        题号: int = 1

    for key, model in (
        (RoundKey("B04"), cases),
        (RoundKey("W04"), cases),
        (RoundKey("V02"), None),
        (RoundKey("V02"), Bad),
        (RoundKey("W03"), (cases[0], cases[0])),
    ):
        with pytest.raises(api.ReplyError):
            api.ReplySchema(key, model)
    contract = api.ReplySchema(RoundKey("V02"), cases)
    message = prompt(contract)
    unsafe = api.Reply(fenced(VALID), "stop")
    with pytest.raises(api.ReplyError, match="repair_budget"):
        contract.receive(
            message,
            unsafe,
            check=good,
            budget=Budget(service_limit=message.template.route.max_output),
        )
    repair = contract.receive(message, unsafe, check=good)
    with pytest.raises(api.ReplyError, match="semantic_rejection"):
        repair.receive(
            api.Reply(VALID, "stop"), approved=repair.prompt.fingerprint, check=lambda _: False
        )
    with pytest.raises(api.ReplyError, match="repair_exhausted"):
        repair.receive(api.Reply(VALID, "stop"), approved=repair.prompt.fingerprint, check=good)
