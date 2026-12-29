"""P02 examples on the active wire must pass the same checks as an actual clean review."""

import json
from types import SimpleNamespace

import pytest

from novel.gateway.profiles.probes import ChapterProbe
from novel.gateway.schema import ReplySchema
from novel.planning.book import Review, check_review
from novel.prompts import RoundKey
from tests.test_schema import prompt

pytestmark = pytest.mark.offline


@pytest.mark.parametrize(
    ("mode", "scope"),
    [("book", "全书"), ("volume", "第1卷"), ("chapter", "第1章"), ("closing", "收束")],
)
def test_case_T03_active_plan_review_example_has_no_conflicting_defects(mode, scope):
    schema = ReplySchema(RoundKey("P02", mode), Review)
    compiled = prompt(schema)
    example = json.loads(compiled.output_format)["示例"]
    report = Review.model_validate(example)
    assert report.处理范围.适用范围 == scope
    assert report.结论 == "可采用"
    (item,) = report.核对项
    action = SimpleNamespace(行动=SimpleNamespace(描述=item.原句, 简称=item.计划落点))
    plan = SimpleNamespace(要求落实表=[], 未决项=[], actions=lambda: (action,))
    assert check_review(plan, report, {}) == "comparison"
    report.处理范围.受影响行动.append(1)
    with pytest.raises(ValueError, match="incomplete_review"):
        check_review(plan, report, {})


def test_case_T03_active_plan_probe_keeps_its_own_shape():
    probe = ReplySchema(RoundKey("P02", "book"), ChapterProbe)
    assert json.loads(probe.output_format)["示例"] == {"章号": 1, "行动": "行动"}
