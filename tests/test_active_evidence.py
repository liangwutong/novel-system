"""Reject inactive providers when observing an active template."""

import pytest

from novel.prompts import RoundKey, load_registry, routes
from ops.tasks import audit

pytestmark = pytest.mark.offline


def sample(card, *, external=False):
    selected = load_registry().resolve(RoundKey(card), external=external)
    return audit.observe_template(selected) | dict(wire="2" * 64)


def test_case_U10_active_old_context_cannot_certify_identical_model_names():
    for scope in (routes.flash_replay(), routes.model_plan("gemini"), routes.compatibility()):
        with scope, pytest.raises(ValueError, match="非当前"):
            sample("W01")
