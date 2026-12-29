"""Illustrative T07 samples only. No real usage, account or ledger."""

from dataclasses import replace
from decimal import Decimal

import pytest

from novel.gateway.budget import BudgetError
from novel.gateway.providers.response import Usage
from novel.prompts.routes import ARGON, CARBON
from ops.study_cost import GeminiAttempt, estimate_gemini

pytestmark = pytest.mark.offline
FX = Decimal("7.25")
ROW = GeminiAttempt("a1", ARGON, "L01", "characters", Usage(100, 20, 120, 25, None, 75, 4))


def test_case_T07_gemini_cost_separates_units_models_and_retry():
    rows = (
        ROW,
        replace(ROW, call_id="a2", retry=True),
        replace(ROW, call_id="b1", model=CARBON, role="L03"),
        replace(ROW, call_id="c1", model=CARBON, role="L02", group="volumes"),
    )
    answer = estimate_gemini(
        rows,
        sampled={"characters": 500, "volumes": 2},
        target={"characters": 1000, "volumes": 1},
        cny_per_usd=FX,
    )
    single = 75 * 29000 + 25 * 1450 + 20 * 145000
    assert answer["models"][ARGON]["cost"] == 2 * single
    assert answer["parts"]["volumes"]["cost"] == single
    result = answer["projected"]
    assert result["cost"] == single * 13 // 2
    assert result["no_cache"] == (100 * 29000 + 20 * 145000) * 13 // 2
    assert (
        result["retries"] == 2
        and result["completion_tokens"] == 130
        and result["reasoning_tokens"] == 26
    )
    assert answer["estimate_only"] and "fits" not in answer


@pytest.mark.parametrize(
    "rows",
    [
        (ROW, ROW),
        (replace(ROW, usage=None),),
        (replace(ROW, model="deepseek-flash"),),
        (replace(ROW, usage=replace(ROW.usage, reasoning_tokens=21)),),
        (replace(ROW, usage=replace(ROW.usage, cached_tokens=None)),),
        (replace(ROW, usage=replace(ROW.usage, total_tokens=121)),),
        ({"archive_only": True},),
    ],
)
def test_case_T07_gemini_cost_refuses_pending_invalid_and_foreign_samples(rows):
    with pytest.raises(BudgetError):
        estimate_gemini(rows, sampled={"characters": 1}, target={"characters": 1}, cny_per_usd=FX)


def test_case_T07_gemini_cost_does_not_guess_crossings():
    with pytest.raises(BudgetError, match="study_missing_unit"):
        estimate_gemini(
            [ROW],
            sampled={"characters": 500},
            target={"characters": 600, "crossings": 2},
            cny_per_usd=FX,
        )
