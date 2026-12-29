"""Replay-only scheduler, deterministic entropy and fixture checkpoints."""

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from threading import Condition
from typing import ClassVar

from novel.bootstrap.config import RuntimeConfig
from novel.bootstrap.runtime import ReplayPorts, build_runtime
from novel.core.runtime import (
    Choice,
    Event,
    LogicalKey,
    Phase,
    RuntimeViolation,
    Scope,
)

ALGORITHM = "hmac-sha256-reject+fy-v1"


def _encode(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=datetime.isoformat
    ).encode("utf-8")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


@dataclass(frozen=True, slots=True)
class Step:
    event: Event
    after: tuple[Event, ...] = ()
    advance_us: int = 0
    fault: str = "pass"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.event, Event)
            or not isinstance(self.after, tuple)
            or len(set(self.after)) != len(self.after)
            or type(self.advance_us) is not int
            or self.advance_us < 0
            or self.fault not in ("pass", "disconnect", "stop")
        ):
            raise RuntimeViolation("invalid_step")


@dataclass(frozen=True, slots=True)
class Case:
    REQUIRED: ClassVar = (
        "initial",
        "objects",
        "index",
        "rights",
        "lock",
        "tokenizer",
        "models",
        "prompts",
        "protocol",
    )
    name: str
    seed: str
    initial_utc: datetime
    initial_fen: int
    versions: tuple[tuple[str, str], ...]
    steps: tuple[Step, ...]

    def __post_init__(self) -> None:
        if (
            not self.name
            or not re.fullmatch("[0-9a-f]{64}", self.seed)
            or self.initial_utc.tzinfo is not UTC
            or type(self.initial_fen) is not int
            or self.initial_fen < 0
            or not isinstance(self.steps, tuple)
            or not isinstance(self.versions, tuple)
            or any(
                not isinstance(p, tuple)
                or len(p) != 2
                or not all(isinstance(x, str) and x for x in p)
                for p in self.versions
            )
            or tuple(k for k, _ in self.versions) != self.REQUIRED
            or any(not re.fullmatch("[0-9a-f]{64}", v) for _, v in self.versions)
        ):
            raise RuntimeViolation("invalid_case")
        seen = set()
        for step in self.steps:
            if step.event in seen or not set(step.after) <= seen:
                raise RuntimeViolation("invalid_script_order")
            seen.add(step.event)

    @property
    def digest(self) -> str:
        return _digest(_encode({"schema": 1, "algorithm": ALGORITHM, "case": asdict(self)}))


@dataclass(frozen=True, slots=True)
class Progress:
    """Only for the synthetic U11 example. Later use the real business receipts."""

    remaining_fen: int
    lease_until: datetime
    attempts: int

    def __post_init__(self) -> None:
        if (
            type(self.remaining_fen) is not int
            or self.remaining_fen < 0
            or type(self.attempts) is not int
            or self.attempts < 0
            or self.lease_until.tzinfo is not UTC
        ):
            raise RuntimeViolation("invalid_progress")


class InjectedStop(BaseException):
    """The harness can stop its own child after recording the reached point."""


class _Seeded:
    algorithm = ALGORITHM

    def __init__(self, case: Case) -> None:
        self._case = case

    def sample(self, key: LogicalKey, purpose: str, ordinal: int, limit: int) -> int:
        prefix = [self.algorithm, self._case.name, asdict(key), purpose, ordinal, limit]
        bound = (2**256 // limit) * limit
        counter = 0
        while True:
            digest = hmac.digest(
                bytes.fromhex(self._case.seed), _encode([*prefix, counter]), "sha256"
            )
            raw = int.from_bytes(digest, "big")
            if raw < bound:
                return raw % limit
            counter += 1


class Controller:
    """The driver releases a *named, already waiting* event. Never sleep to guess."""

    def __init__(
        self, cfg: RuntimeConfig, case: Case, expected_digest: str, inputs: Mapping[str, bytes]
    ):
        if set(inputs) != set(Case.REQUIRED) or any(
            not isinstance(inputs[k], bytes) or _digest(inputs[k]) != v for k, v in case.versions
        ):
            raise RuntimeViolation("initial_inputs_changed")
        if case.digest != expected_digest or case.initial_fen > cfg.budget_fen:
            raise RuntimeViolation("fixture_mismatch")
        self.case = case
        self._condition = Condition()
        self._script = {s.event: s for s in case.steps}
        self._pending: set[Event] = set()
        self._released: list[Event] = []
        self._trace: list[tuple[str, Event]] = []
        self._utc = case.initial_utc
        self._mono = 0
        scope = Scope(cfg.space, cfg.subject, cfg.fingerprint)
        self.ports = ReplayPorts(scope, self, _Seeded(case), self._arrive)
        self.runtime = build_runtime(cfg, replay=self.ports)

    def utc_now(self) -> datetime:
        with self._condition:
            return self._utc

    def monotonic_ns(self) -> int:
        with self._condition:
            return self._mono

    @property
    def released(self) -> tuple[Event, ...]:
        with self._condition:
            return tuple(self._released)

    @property
    def trace(self) -> tuple[tuple[str, Event], ...]:
        with self._condition:
            return tuple(self._trace)

    def _arrive(self, event: Event) -> None:
        with self._condition:
            step = self._script.get(event)
            if (
                step is None
                or event in self._pending
                or event in self._released
                or not set(step.after) <= set(self._released)
            ):
                raise RuntimeViolation("unexpected_arrival")
            self._pending.add(event)
            self._trace.append(("arrive", event))
            self._condition.notify_all()
            if not self._condition.wait_for(lambda: event in self._released, timeout=10):
                raise RuntimeViolation("release_watchdog")
            if step.fault == "disconnect":
                raise ConnectionError("scripted_disconnect")
            if step.fault == "stop":
                raise InjectedStop()

    def wait_for(self, event: Event) -> None:
        with self._condition:
            if event not in self._script or event in self._released:
                raise RuntimeViolation("unexpected_wait")
            if not self._condition.wait_for(lambda: event in self._pending, timeout=5):
                raise RuntimeViolation("arrival_watchdog")

    def release(self, event: Event) -> None:
        with self._condition:
            if event not in self._pending or self.case.steps[len(self._released)].event != event:
                raise RuntimeViolation("early_or_wrong_release")
            delay = self._script[event].advance_us
            self._utc += timedelta(microseconds=delay)
            self._mono += delay * 1000
            self._pending.remove(event)
            self._released.append(event)
            self._trace.append(("release", event))
            self._condition.notify_all()

    def finish(self) -> None:
        with self._condition:
            if self._pending or len(self._released) != len(self._script):
                raise RuntimeViolation("incomplete_script")

    def checkpoint(self, progress: Progress) -> bytes:
        with self._condition:
            if self._pending or progress.remaining_fen > self.case.initial_fen:
                raise RuntimeViolation("unsafe_snapshot")
            return _encode(
                {
                    "schema": 1,
                    "fixture": self.case.digest,
                    "scope": asdict(self.runtime.scope),
                    "trace": [[action, asdict(event)] for action, event in self._trace],
                    "utc": self._utc,
                    "progress": asdict(progress),
                    "bindings": [asdict(x) for x in self.runtime.ids.records()],
                    "choices": [asdict(x) for x in self.runtime.choices.records()],
                }
            )

    @classmethod
    def resume(
        cls,
        cfg: RuntimeConfig,
        case: Case,
        expected_digest: str,
        data: bytes,
        expected_state: str,
        inputs: Mapping[str, bytes],
    ):
        if _digest(data) != expected_state:
            raise RuntimeViolation("snapshot_digest")
        controller = cls(cfg, case, expected_digest, inputs)
        try:
            source = json.loads(data)
            if (
                source["schema"] != 1
                or source["fixture"] != case.digest
                or source["scope"] != asdict(controller.runtime.scope)
            ):
                raise RuntimeViolation("snapshot_scope")
            for action, record in source["trace"]:
                event = Event(
                    Phase(record["phase"]), LogicalKey(**record["key"]), record["attempt"]
                )
                if action == "arrive":
                    if (
                        event not in controller._script
                        or event in controller._released
                        or event in controller._pending
                        or not set(controller._script[event].after) <= set(controller._released)
                    ):
                        raise RuntimeViolation("snapshot_history")
                    controller._pending.add(event)
                    controller._trace.append(("arrive", event))
                elif action == "release":
                    controller.release(event)
                else:
                    raise RuntimeViolation("snapshot_event")
            # The old counter has no meaning in the new process.
            controller._mono = 0
            for binding in source["bindings"]:
                controller.runtime.ids.bind(LogicalKey(**binding["key"]), binding["actual"])
            for item in source["choices"]:
                controller.runtime.choices.restore(
                    Choice(
                        LogicalKey(**item["key"]),
                        item["purpose"],
                        item["algorithm"],
                        item["limit"],
                        tuple(item["inputs"]),
                        tuple(item["samples"]),
                        tuple(item["shown"]),
                    )
                )
            saved = source["progress"]
            progress = Progress(
                saved["remaining_fen"],
                datetime.fromisoformat(saved["lease_until"]),
                saved["attempts"],
            )
            if controller.checkpoint(progress) != data:
                raise RuntimeViolation("snapshot_changed")
            return controller, progress
        except RuntimeViolation:
            raise
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError, RecursionError):
            raise RuntimeViolation("invalid_snapshot") from None
