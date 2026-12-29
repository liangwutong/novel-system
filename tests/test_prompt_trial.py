"""An explicit paired trial uses the amended instruction. Other P07 modes stay pinned."""

from dataclasses import replace

import pytest

from novel.core.material import Request, Versions
from novel.prompts import RegistryError, RoundKey, load_registry
from novel.prompts.routes import primary

pytestmark = pytest.mark.offline


def test_case_T01_explicit_trial_preserves_the_original_instruction_set():
    base = load_registry()
    key = RoundKey("P07", "trial", 2)
    v = load_registry(key)
    default = RoundKey("P07")
    assert v.resolve(default) == base.resolve(default)
    assert v.resolve(RoundKey("P07", "compare")) == base.resolve(RoundKey("P07", "compare"))
    assert v.rounds[key].required == base.rounds[default].required + ("共同清单", "试写要求")
    req = Request("甲", "planning", 1, "试写", Versions("甲", "章", 1, 0, 1, 3, 1, 1, 1), {})
    copy = v.for_request(req, key)
    assert primary(key) == copy.route == base.resolve(default).route
    assert (
        "同位替换" in copy.system and "整表重建" in copy.system and "仅比较初拟" not in copy.system
    )
    assert "同位替换" not in v.resolve(default).system
    assert v.format_retry(copy, reason="structure").system.startswith(copy.system)
    with pytest.raises(RegistryError):
        v.resolve(RoundKey("P02", "pair", 2))
    with pytest.raises(RegistryError):
        v.resolve(RoundKey("P07", "trial"))
    with pytest.raises(RegistryError):
        v.for_request(replace(req, expected=replace(req.expected, instruction=3)), key)
