"""A disabled OS identity does not reserve or emulate any system account."""

import os

import pytest

from novel.bootstrap.config import ConfigError, load_config

pytestmark = pytest.mark.offline


def test_case_U02_live_only_explicit_os_binding(tmp_path):
    base, run = tmp_path / "base.toml", tmp_path / "run.toml"

    def bind(uid):
        base.write_text(
            f"[accounts]\nlive={uid}\nproduction=false\ndevelopment=false\nreplay=false"
        )

    bind(os.geteuid())
    run.write_text('space="live"')
    assert not load_config(run, base=base, environ={}).gateway.outbound
    for other in ("replay", "production", "development"):
        run.write_text(f'space="{other}"')
        with pytest.raises(ConfigError):
            load_config(run, base=base, environ={})
    run.write_text('space="live"')
    for rejected in ("false", "true", str(os.geteuid() + 1)):
        bind(rejected)
        with pytest.raises(ConfigError):
            load_config(run, base=base, environ={})
