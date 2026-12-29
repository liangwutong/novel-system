"""Default and archived model plans share business protocols, never authority."""

from dataclasses import replace

import pytest

from novel.prompts import RoundKey, load_registry, routes

pytestmark = pytest.mark.offline


def test_case_T01_flash_default_all_rounds():
    registry = load_registry()
    assert registry.cards and set(registry.cards) == {key.card for key in registry.rounds}
    for key, spec in registry.rounds.items():
        if spec.route is None:
            continue
        route = spec.route
        assert route == routes.primary(key) == routes.flash(key)
        assert (route.provider, route.model) == ("deepseek", "deepseek-flash")
        assert route.max_output < route.window <= 1048576
        assert route.format == ("text" if spec.kind == "text" else "json_object")
        assert routes.allows(key, route) and not routes.allows(key, replace(route, max_output=1))
    for key in (RoundKey("P02", "pair", 2), RoundKey("P07", "trial", 2)):
        assert routes.primary(key).model == "deepseek-flash"
    for k in ("W04", "V04", "V05", "L04", "L05", "W02"):
        assert all(
            x.route.reasoning == "off"
            for key, x in registry.rounds.items()
            if key.card == k and x.route
        )
    for k in (
        "I01",
        "P01",
        "P03",
        "P07",
        "P02",
        "A01",
        "A02",
        "F01",
        "F03",
        "F04",
        "F05",
        "L02",
        "V01",
        "V03",
        "V06",
    ):
        assert all(
            x.route.reasoning == "high"
            for key, x in registry.rounds.items()
            if key.card == k and x.route
        )
    writer = RoundKey("W04")
    assert routes.flash(writer, thinking=True) == replace(routes.flash(writer), reasoning="high")
    assert routes.primary(writer).reasoning == "off"
    with pytest.raises(ValueError):
        routes.flash(RoundKey("P02"), thinking=False)


def test_case_T01_explicit_multi_compatibility_never_becomes_a_fallback():
    w = RoundKey("W04")
    assert routes.primary(w).model == "deepseek-flash"
    with routes.compatibility():
        assert routes.primary(w).model == "kimi-k3.1-pro"
        assert not routes.independent(RoundKey("P02"), "deepseek", "deepseek")
    assert routes.primary(w) == routes.flash(w)
    assert routes.alternate(w) is None
    assert routes.independent(RoundKey("P02", "replacement"), "deepseek", "deepseek")
    assert not routes.independent(w, "deepseek", "deepseek")
    assert not routes.independent(RoundKey("P02"), None, "deepseek")
