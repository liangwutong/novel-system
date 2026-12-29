"""The two edges of a V04 replacement must remain on opposite sides of its text."""

import pytest

from novel.prompts import RoundKey
from tests.test_compile import block, build

pytestmark = pytest.mark.offline


def test_case_T02_revision_reads_left_target_right_in_manuscript_order():
    items = (
        block("视角", "定点返修，许川视角。"),
        block("修改范围", "第二段。"),
        block("问题", "收件动作尚未完成。"),
        block("通过条件", "许川接到原件。"),
        block("接缝", "桥上的灯熄了。", 2),
        block("待换原文或原意", "沈禾把手往回一缩。", 3),
        block("接缝", "船已经开了。", 4),
    )
    result = build(items, RoundKey("V04"))
    assert tuple(i.slot for i in result.manifest) == tuple(i.slot for i in items)
    assert sorted(items, key=lambda x: result.user.index(x.text)) == list(items)
