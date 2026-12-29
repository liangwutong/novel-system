"""T08. Exercise approved alternate routes, never a live endpoint."""

import json
from dataclasses import replace

import pytest

from novel.gateway.providers import compile_request
from novel.gateway.schema import ReplySchema
from novel.prompts import RoundKey, load_registry
from novel.prompts.compile import compile_prompt
from tests.transport.test_dispatch import run as run
from tests.transport.test_provider_integration import URLS, Extract

pytestmark = [pytest.mark.offline, pytest.mark.usefixtures("archived_plan")]


@pytest.mark.parametrize(
    "code,source,target,reasoning,format_name",
    [
        ("W04", None, "qwen", "off", "text"),
        ("V05.volume", None, "qwen", "off", "text"),
        ("V04", None, "qwen", "off", "text"),
        ("W03", None, "qwen", "off", "json_schema"),
        ("L06.batch", None, "qwen", "high", "json_schema"),
        ("P01", None, "kimi", "high", "json_schema"),
        ("I01", None, "kimi", "low", "json_schema"),
        ("W01", "kimi", "qwen", "off", "json_schema"),
        ("P02", "qwen", "kimi", "high", "json_schema"),
        ("B03.P01", None, "kimi", "low", "json_schema"),
    ],
)
def test_case_T08_alternate_keeps_reserves(code, source, target, reasoning, format_name):
    from novel.prompts.routes import allows, alternate

    key = RoundKey(*code.split("."))
    original = load_registry().rounds[key].route
    route = alternate(key, source)
    assert (route.provider, route.reasoning, route.format) == (target, reasoning, format_name)
    assert (route.max_output, route.window) == (original.max_output, original.window)
    assert allows(key, route)
    assert not allows(key, replace(route, max_output=1))
    assert load_registry().resolve(key, route=route).route == route


def test_case_T08_mandatory_independence_and_no_creative_substitute():
    from novel.prompts.routes import alternate, independent

    for key in [RoundKey("A01"), RoundKey("A02"), RoundKey("P01", "alternate"), RoundKey("W01")]:
        assert alternate(key) is None
    assert independent(RoundKey("W01"), "kimi", "qwen")
    assert not independent(RoundKey("W01"), "kimi", "kimi")
    assert not independent(RoundKey("W01"), "unknown", "qwen")


def test_case_T08_alternate_schema_and_actual_provider_fields(run):
    from novel.gateway.schema import Reply
    from novel.prompts.routes import alternate

    prepare, *_ = run
    client, job, *_ = prepare("I01")
    key = job.schema.key
    route = alternate(key)
    schema = ReplySchema(key, Extract, route=route)
    compiled = compile_prompt(
        job.request,
        key,
        job.blocks,
        receiver=replace(job.receiver, provider="kimi"),
        purpose=job.purpose,
        cutoff=0,
        moment=2,
        route=route,
        output_format=schema.output_format,
    )
    wire = compile_request(client.config, compiled, stream=False)
    body = json.loads(wire.body)
    assert wire.url == URLS["kimi"] + "/chat/completions"
    assert body["model"] == "kimi-k3.1-pro" and body["reasoning_effort"] == "low"
    assert "enable_thinking" not in body
    assert load_registry().format_retry(compiled.template, reason="structure").route == route
    assert (
        schema.receive(
            compiled, Reply('{"段号":1,"引句":"柜上。"}', "stop"), check=lambda _: True
        ).value.段号
        == 1
    )
    with pytest.raises(ValueError):
        job.schema.receive(compiled, Reply("{}", "stop"), check=lambda _: True)
    review = RoundKey("W01")
    assert (
        ReplySchema(review, Extract, route=alternate(review, "kimi")).output_format
        != ReplySchema(review, Extract).output_format
    )


def test_case_T08_route_policy_and_no_topic_or_content_switch():
    from novel.gateway.profiles.migration import comparison, decision, review_plan
    from novel.gateway.profiles.registry import ProfileError

    assert decision("rate_limited") == "wait"
    assert decision("timeout") == "recover"
    assert decision("content") == "stop"
    assert decision("retired") == "switch"
    with pytest.raises(ProfileError):
        decision("genre")
    assert comparison("qwen", "kimi", "deepseek")
    assert not comparison("kimi", "kimi", "deepseek")
    assert not comparison("qwen", "kimi", None)
    target, independent_extraction = review_plan(
        RoundKey("V02"), "kimi", {"qwen", "kimi"}, extractor="qwen"
    )
    assert target.provider == "qwen" and independent_extraction.provider == "kimi"
    with pytest.raises(ProfileError):
        review_plan(RoundKey("W01"), "kimi", {"kimi"})
    with pytest.raises(ProfileError):
        review_plan(RoundKey("A02"), "kimi", {"qwen", "kimi"})
