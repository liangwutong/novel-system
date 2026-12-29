"""The active replay identity must never inherit live access."""

from pathlib import Path

import pytest

from novel.bootstrap.config import load_config

pytestmark = pytest.mark.offline


def test_case_U02_active_replay_never_inherits_old_live_grant():
    cfg = load_config(
        Path(__file__).parents[1] / "config/deepseek.example.toml",
        environ={"NOVEL_SPACE": "live"},
    )
    assert cfg.space == "replay" and cfg.gateway.replay
    assert not cfg.gateway.outbound and cfg.budget_fen == 0
    (endpoint,) = cfg.gateway.endpoints
    assert endpoint.provider == "deepseek" and endpoint.credential_ref is None
