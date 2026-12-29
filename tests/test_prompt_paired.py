"""Only the explicit paired review can use this second protocol."""

import pytest

from novel.prompts import RegistryError, RoundKey, load_registry
from novel.prompts.routes import primary
from tests.test_compile import REQUEST


@pytest.mark.offline
def test_case_T01_pair_review_is_explicit_and_scoped_to_the_original_instruction():
    key = RoundKey("P02", "pair", 2)
    default = RoundKey("P02", "chapter")
    base = load_registry()
    with pytest.raises(RegistryError):
        base.resolve(key)
    registry = load_registry(key)
    job = registry.for_request(REQUEST, key)
    assert primary(key) == job.route == base.resolve(default).route
    assert registry.rounds[key].required == base.rounds[default].required
    assert "两案编号分别交一份" in job.system
    assert registry.resolve(default) == base.resolve(default)
    with pytest.raises(RegistryError):
        registry.resolve(RoundKey("P07", "trial", 2))
