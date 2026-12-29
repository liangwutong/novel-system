"""Only the replay space accepts injected controls. No fixture import at runtime."""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from novel.core.runtime import (
    Bindings,
    Choices,
    Clock,
    Event,
    LogicalKey,
    RandomSource,
    Runtime,
    RuntimeViolation,
    Scope,
)

from .config import RuntimeConfig


class _SystemClock:
    def utc_now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ns(self) -> int:
        return time.monotonic_ns()


class _SystemRandom:
    algorithm = "secrets-randbelow+fy-v1"

    def sample(self, key: LogicalKey, purpose: str, ordinal: int, limit: int) -> int:
        return secrets.randbelow(limit)


def _pass(event: Event) -> None:
    """Production checkpoints do not delay workers."""


@dataclass(frozen=True, slots=True)
class ReplayPorts:
    scope: Scope
    clock: Clock
    source: RandomSource
    arrive: Callable[[Event], None]


def build_runtime(config: RuntimeConfig, *, replay: ReplayPorts | None = None) -> Runtime:
    """One assembly per task run, after load_config and before accessing receipts."""
    scope = Scope(config.space, config.subject, config.fingerprint)
    if config.gateway.replay != (replay is not None):
        raise RuntimeViolation("runtime_boundary")
    if replay is not None:
        if replay.scope != scope:
            raise RuntimeViolation("replay_boundary")
        return Runtime(
            scope, replay.clock, Bindings(), Choices(replay.source, replay=True), replay.arrive
        )
    return Runtime(scope, _SystemClock(), Bindings(), Choices(_SystemRandom(), replay=False), _pass)
