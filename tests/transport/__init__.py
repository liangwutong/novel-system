"""Test-only transport. There is no network implementation or fallback here."""

from dataclasses import dataclass
from threading import Lock

from novel.core.runtime import Runtime, Scope
from novel.prompts.compile.model import canonical

from .mapping import (
    ReplayMismatch,
    aliases_for,
    compare,
    decode,
    digest,
    frames_for,
    project,
    require,
)

__all__ = ["Receipt", "Replay", "ReplayMismatch"]


@dataclass(frozen=True, slots=True)
class Receipt:
    fixture: str
    scope: Scope
    event: str
    fingerprint: str
    frames_sha256: tuple[str, ...]


_LOCATION = "schema card mode revision parent chapter scene branch step attempt".split()
_CONTEXT = set(
    "snapshot materials permission prerequisites budget retry purpose receiver viewpoint template cutoff moment tools contract".split()
)
_INVALID = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
    RecursionError,
    OverflowError,
)


class Replay:
    @property
    def runtime(self):
        return self._runtime

    def __init__(
        self,
        runtime: Runtime,
        fixture_bytes: bytes,
        expected_sha256: str,
        *,
        dependencies,
        receipts=(),
    ):
        require(type(runtime) is Runtime and runtime.scope.space == "replay", "replay_scope")
        require(
            type(fixture_bytes) is bytes and digest(fixture_bytes) == expected_sha256,
            "fixture_digest",
        )
        self._runtime = runtime
        self._pin = expected_sha256
        self._lock = Lock()
        self._failed = False
        self._events = {}
        self._used = {}
        try:
            fixture = decode(fixture_bytes.decode())
            require(
                type(fixture["schema"]) is int
                and fixture["schema"] == 1
                and fixture["reviewed"] is True,
                "fixture_version",
            )
            require(
                {"rules", "prompts", "models", "materials", "protocol"}
                <= fixture["dependencies"].keys(),
                "dependencies",
            )
            compare(fixture["dependencies"], dependencies, "dependencies")
            names = set()
            for event in fixture["events"]:
                name = event["name"]
                req = event["request"]
                locator = req["locator"]
                key = canonical(locator)
                require(name not in names and key not in self._events, "duplicate_event")
                require(set(event["after"]) <= names, "dependency_order")
                require(
                    req.keys() == {"locator", "context", "body", "body_sha256", "marks"}
                    and locator.keys() == set(_LOCATION)
                    and _CONTEXT <= req["context"].keys(),
                    "incomplete_request",
                )
                require(
                    locator["schema"] == fixture["schema"] and event["frames"], "fixture_version"
                )
                require(digest(canonical(req).encode()) == event["sha256"], "request_digest")
                self._events[key] = event
                names.add(name)
            require(names, "empty_fixture")
            for saved in receipts:
                require(
                    type(saved) is Receipt and saved.event not in self._used, "duplicate_receipt"
                )
                match = next((e for e in self._events.values() if e["name"] == saved.event), None)
                require(match is not None, "unknown_receipt")
                bindings = aliases_for(match, runtime.ids)
                raw = project(match["request"], match, bindings)
                self._record(match, raw, digest(canonical(raw).encode()), bindings)
                require(self._used[saved.event][0] == saved, "stale_receipt")
        except _INVALID:
            raise ReplayMismatch("invalid_fixture") from None

    def _locate(self, locator):
        event = self._events.get(canonical(locator))
        if event is not None:
            return event
        # Only diagnose the first field where every registered prefix stops
        # matching. Never use a partially matching fixture as a fallback.
        candidates = [e["request"]["locator"] for e in self._events.values()]
        for name in _LOCATION:
            candidates = [
                item
                for item in candidates
                if name in locator
                and type(locator[name]) is type(item[name])
                and locator[name] == item[name]
            ]
            require(candidates, "locator." + name)
        raise ReplayMismatch("locator.extra")

    def _record(self, event, packet, fingerprint, aliases):
        name = event["name"]
        require(set(event["after"]) <= self._used.keys(), "dependency")
        if name in self._used:
            prior, frames = self._used[name]
            require(prior.fingerprint == fingerprint, "conflicting_delivery")
            return frames
        frames = frames_for(event, aliases, packet["context"]["materials"])
        record = Receipt(
            self._pin, self._runtime.scope, name, fingerprint, tuple(map(digest, frames))
        )
        self._used[name] = (record, frames)
        return frames

    def __call__(self, frozen: bytes, *, fingerprint: str, verified: bool) -> tuple[bytes, ...]:
        with self._lock:
            require(not self._failed, "replay_stopped")
            self._failed = True
            try:
                require(
                    verified is True and type(frozen) is bytes and digest(frozen) == fingerprint,
                    "original_fingerprint",
                )
                packet = decode(frozen.decode())
                require(canonical(packet).encode() == frozen, "noncanonical_request")
                event = self._locate(packet["locator"])
                require(set(event["after"]) <= self._used.keys(), "dependency")
                aliases = aliases_for(event, self._runtime.ids)
                mapped = project(packet, event, aliases, reverse=True)
                compare(event["request"], mapped, "request")
                require(digest(canonical(mapped).encode()) == event["sha256"], "mapped_digest")
                frames = self._record(event, packet, fingerprint, aliases)
            except _INVALID:
                raise ReplayMismatch("invalid_request") from None
            self._failed = False
            return frames

    def receipts(self) -> tuple[Receipt, ...]:
        with self._lock:
            return tuple(record for record, _ in self._used.values())

    def finish(self):
        with self._lock:
            require(
                not self._failed and len(self._used) == len(self._events), "unconsumed_or_failed"
            )
