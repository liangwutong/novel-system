"""Execution ports and immutable records, independent of business and storage code."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from threading import Lock
from typing import Protocol


class RuntimeViolation(ValueError):
    """Machine-readable error code only. Do not echo keys or payloads."""


class Clock(Protocol):
    def utc_now(self) -> datetime: ...
    def monotonic_ns(self) -> int: ...


def remaining_ns(clock: Clock, until: datetime) -> int:
    """Exact half-open UTC expiry. Never persist the process monotonic origin."""
    if not isinstance(until, datetime) or until.tzinfo is None or until.utcoffset() is None:
        raise RuntimeViolation("naive_deadline")
    delta = until.astimezone(UTC) - clock.utc_now()
    return max(0, ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000)


def wake_at_ns(clock: Clock, until: datetime) -> int:
    return clock.monotonic_ns() + remaining_ns(clock, until)


def _token(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


@dataclass(frozen=True, slots=True, order=True)
class LogicalKey:
    domain: str
    origin: str
    parent: str
    operation: str
    branch: str
    item: int

    def __post_init__(self) -> None:
        labels = (self.domain, self.origin, self.parent, self.operation, self.branch)
        if not all(map(_token, labels)) or type(self.item) is not int or self.item < 1:
            raise RuntimeViolation("invalid_logical_key")


@dataclass(frozen=True, slots=True)
class Binding:
    key: LogicalKey
    actual: str


class Bindings:
    """Bind IDs from the real allocator, never allocate from callback arrival order."""

    def __init__(self) -> None:
        self._forward: dict[LogicalKey, str] = {}
        self._reverse: dict[tuple[str, str], LogicalKey] = {}
        self._lock = Lock()

    def bind(self, key: LogicalKey, actual: str) -> None:
        if not isinstance(key, LogicalKey) or not _token(actual):
            raise RuntimeViolation("invalid_binding")
        scoped = (key.domain, actual)
        with self._lock:
            if self._forward.get(key, actual) != actual or self._reverse.get(scoped, key) != key:
                raise RuntimeViolation("binding_conflict")
            self._forward[key] = actual
            self._reverse[scoped] = key

    def resolve(self, key: LogicalKey) -> str:
        with self._lock:
            if key not in self._forward:
                raise RuntimeViolation("unbound_key")
            return self._forward[key]

    def key_for(self, domain: str, actual: str) -> LogicalKey:
        with self._lock:
            if (domain, actual) not in self._reverse:
                raise RuntimeViolation("unbound_identifier")
            return self._reverse[domain, actual]

    def records(self) -> tuple[Binding, ...]:
        with self._lock:
            return tuple(Binding(k, v) for k, v in sorted(self._forward.items()))


class RandomSource(Protocol):
    algorithm: str

    def sample(self, key: LogicalKey, purpose: str, ordinal: int, limit: int) -> int: ...


@dataclass(frozen=True, slots=True)
class Choice:
    key: LogicalKey
    purpose: str
    algorithm: str
    limit: int
    inputs: tuple[str, ...]
    samples: tuple[int, ...]
    shown: tuple[str, ...]


def _permutation(items: tuple[str, ...], samples: tuple[int, ...]) -> tuple[str, ...]:
    result = list(items)
    for i, j in zip(range(len(items) - 1, 0, -1), samples, strict=True):
        result[i], result[j] = result[j], result[i]
    return tuple(result)


class Choices:
    """One frozen draw or Fisher-Yates presentation per logical object and purpose."""

    def __init__(self, source: RandomSource, *, replay: bool) -> None:
        self._source = source
        self._replay = replay
        self._records: dict[tuple[LogicalKey, str], Choice] = {}
        self._lock = Lock()

    def _get(
        self,
        key: LogicalKey,
        purpose: str,
        limit: int,
        items: tuple[str, ...],
        saved: Choice | None = None,
    ) -> Choice:
        if not isinstance(key, LogicalKey) or not _token(purpose):
            raise RuntimeViolation("invalid_decision")
        if (
            not isinstance(items, tuple)
            or not all(map(_token, items))
            or len(set(items)) != len(items)
        ):
            raise RuntimeViolation("invalid_options")
        if type(limit) is not int or (limit != 0 if items else not 1 <= limit < 2**63):
            raise RuntimeViolation("invalid_limit")
        bounds = tuple(range(len(items), 1, -1)) if items else (limit,)
        slot = (key, purpose)
        with self._lock:
            previous = self._records.get(slot)
            if previous is not None:
                if (
                    previous.limit != limit
                    or previous.inputs != items
                    or (saved and previous != saved)
                ):
                    raise RuntimeViolation("changed_decision")
                return previous
            if saved is not None and not self._replay:
                samples = saved.samples
            else:
                samples = tuple(
                    self._source.sample(key, purpose, i, b) for i, b in enumerate(bounds)
                )
            if (
                not isinstance(samples, tuple)
                or len(samples) != len(bounds)
                or any(
                    type(v) is not int or not 0 <= v < b
                    for v, b in zip(samples, bounds, strict=True)
                )
            ):
                raise RuntimeViolation("invalid_draw")
            shown = _permutation(items, samples) if items else ()
            result = Choice(key, purpose, self._source.algorithm, limit, items, samples, shown)
            if saved is not None and result != saved:
                raise RuntimeViolation("choice_mismatch")
            self._records[slot] = result
            return result

    def draw(self, key: LogicalKey, purpose: str, limit: int) -> int:
        return self._get(key, purpose, limit, ()).samples[0]

    def order(self, key: LogicalKey, purpose: str, items: tuple[str, ...]) -> tuple[str, ...]:
        if not items:
            raise RuntimeViolation("empty_options")
        return self._get(key, purpose, 0, items).shown

    def restore(self, record: Choice) -> None:
        self._get(record.key, record.purpose, record.limit, record.inputs, record)

    def records(self) -> tuple[Choice, ...]:
        with self._lock:
            return tuple(self._records[k] for k in sorted(self._records))


class Phase(StrEnum):
    BEFORE_CLAIM = "before_claim"
    AFTER_CLAIM = "after_claim"
    BEFORE_SEND = "before_send"
    AFTER_SEND = "after_send"
    BEFORE_RECEIVE = "before_receive"
    AFTER_RECEIVE = "after_receive"
    AFTER_WRITE = "after_write"
    BEFORE_COMMIT = "before_commit"
    AFTER_COMMIT = "after_commit"


@dataclass(frozen=True, slots=True)
class Event:
    phase: Phase
    key: LogicalKey
    attempt: int = 1

    def __post_init__(self) -> None:
        if (
            not isinstance(self.phase, Phase)
            or not isinstance(self.key, LogicalKey)
            or type(self.attempt) is not int
            or self.attempt < 1
        ):
            raise RuntimeViolation("invalid_event")


@dataclass(frozen=True, slots=True)
class Scope:
    space: str
    subject: str
    config_fingerprint: str


@dataclass(frozen=True, slots=True)
class Runtime:
    scope: Scope
    clock: Clock
    ids: Bindings
    choices: Choices
    _arrive: Callable[[Event], None]

    def require_scope(self, scope: Scope) -> None:
        if scope != self.scope:
            raise RuntimeViolation("receipt_scope")

    def hit(self, phase: Phase, key: LogicalKey, attempt: int = 1) -> None:
        self._arrive(Event(phase, key, attempt))
