"""The compiler keeps the same evidence order for both permutations."""

import pytest

from novel.prompts import RoundKey
from tests.test_compile import block, build


@pytest.mark.offline
def test_case_T02_common_limits_precede_the_anonymous_choices():
    key = RoundKey("A02")
    order = ("许可范围", "硬条件", "共同处境", "共用原段", "匿名两案", "可比经历")
    items = tuple(block(slot, f"正文片段{i}") for i, slot in enumerate(order))
    text = build(tuple(reversed(items)), key).user
    indexes = [text.index(item.text) for item in items]
    assert indexes == sorted(indexes)
