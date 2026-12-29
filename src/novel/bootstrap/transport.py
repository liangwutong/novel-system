"""Bootstrap chooses one transport. A replay never acquires a live fallback."""

import os

from .config import RuntimeConfig


def transport_for(
    config: RuntimeConfig, *, replay=None, grant=None, active=None, live_factory=None
):
    if config.gateway.replay:
        if replay is None:
            raise PermissionError("missing_replay")
        if grant is not None or active is not None:
            raise PermissionError("mixed_transport")
        return replay
    if (
        os.environ.get("NOVEL_EXECUTION") != "live"
        or config.space not in ("live", "production")
        or replay is not None
        or grant is None
        or live_factory is not None
    ):
        raise PermissionError("live_disabled")
    from novel.gateway.profiles.live import LiveTransport

    return LiveTransport(config, grant, active)
