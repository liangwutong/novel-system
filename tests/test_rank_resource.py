"""U10. Pair inference is local. Missing execution or a new weight version blocks G06."""

import pytest

from ops import encoder
from ops.tasks import resources

pytestmark = pytest.mark.offline


def test_case_U10_changed_pair_resource_invalidates_probe(monkeypatch):
    class Runner:
        def __enter__(self):
            self.version = versions.pop(0)
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(encoder, "Reranker", Runner)
    versions = ["b" * 64, "c" * 64]
    ports = {"排": resources.rank_port}
    prior = resources.measure(ports)
    assert prior["排"]["ready"] and not prior["服"]["ready"]
    with pytest.raises(ValueError, match="排.*变化"):
        resources.measure(ports, prior)
    with pytest.raises(ValueError, match="排.*未就绪"):
        resources.measure(ports)
