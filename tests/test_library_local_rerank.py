"""G06. Exercise full local scoring separately from fixed ranking examples."""

from dataclasses import replace

import pytest

from ops.encoder import EncoderError, Reranker
from tests.test_library_rank import item, recall

pytestmark = pytest.mark.offline


def test_case_G06_local_role_inversion_and_actual_window():
    from novel.library.rank import Direction, Ranker

    actor = "师父掏出自己的积蓄，替徒弟把账还清了。"
    reverse = "徒弟掏出自己的积蓄，替师父把账还清了。"
    samples = ("", actor), ("", reverse)
    with Reranker() as local:
        for i, (a, b) in enumerate((("师父", "徒弟"), ("徒弟", "师父"))):
            row = local.score(f"行动者是{a}，对象是{b}。行动是替对方还清债务。", samples)
            assert row.version == local.version and row.items[i].logit > row.items[1 - i].logit
            assert row.items[i].quote_end == len(samples[i][1])
        # When roles are only implied, the real scorer can prefer the reversed case.
        # Require program evidence to screen that case, regardless of score.
        data = recall(keyword=[replace(item(1), quote=reverse), replace(item(2), quote=actor)])
        correct = Ranker(
            local,
            verify=lambda _: True,
            direction=lambda _, c: (
                Direction("徒弟", "师父", "代为还债") if c.group == "1" else None
            ),
        )
        chosen = correct.rank(data)
        assert tuple(c.quote for c in chosen.selected) == (actor,)
        with pytest.raises(EncoderError, match="input_too_long"):
            local.score("账册" * 3000, samples)
        long = local.score("代为还债", (("描述" * 600, actor * 300),)).items[0]
        assert (
            long.tokens == sum(count for _, _, count in long.windows)
            and len(long.windows) > 1
            and all(count <= 1024 for _, _, count in long.windows)
            and long.quote_end == len(actor) * 300
            and long.description_end <= 192
        )
