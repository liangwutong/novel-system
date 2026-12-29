"""Source-specific policy intersections. No file or service access."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class RightsError(ValueError):
    """Internal reason only. Do not include a credential, location or quotation."""


def require(valid, reason="invalid_permission"):
    if not valid:
        raise RightsError(reason)


def label(*values):
    for item in values:
        require(type(item) is str and item.isprintable() and item.strip() == item and bool(item))
        require("*" not in item)


def positive(value, minimum=1):
    require(type(value) is int and minimum <= value < 2**63, "invalid_number")


def digest(value):
    require(
        type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
        "invalid_digest",
    )


def utc(value):
    require(type(value) is datetime and value.utcoffset() == timedelta(0), "utc_required")
    return value.astimezone(UTC)


def encode(value) -> bytes:
    def timestamp(v):
        return utc(v).isoformat(timespec="microseconds")

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=timestamp,
    ).encode("utf-8")


def fingerprint(value) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class Window:
    first: int
    start: int
    last: int
    end: int

    def __post_init__(self):
        positive(self.first)
        positive(self.start, 0)
        positive(self.last, self.first)
        positive(self.end)
        require(self.first != self.last or self.start < self.end, "invalid_window")

    def covers(self, other: "Window") -> bool:
        return (self.first, self.start) <= (other.first, other.start) and (self.last, self.end) >= (
            other.last,
            other.end,
        )


class Action(StrEnum):
    EXAMPLE = "example"
    READ = "read"
    DISPLAY = "display"
    RETAIN = "retain"
    PARSE = "parse"
    EMBED = "embed"
    SEARCH = "search"
    ANNOTATE = "annotate"
    COMPARE = "compare"
    SEND = "send"
    JOINT = "joint"
    PROVIDER_RETENTION = "provider_retention"


@dataclass(frozen=True, slots=True)
class Receiver:
    role: str
    provider: str
    region: str
    retention_seconds: int | None
    cache: bool
    logs: bool

    def __post_init__(self):
        label(self.role, self.provider, self.region)
        if self.retention_seconds is None:
            # No contractual duration cap. U12 requires a separate, exact permission.
            require(
                self.provider == "deepseek" and self.region == "cn" and self.cache and self.logs,
                "external_retention",
            )
        else:
            positive(self.retention_seconds, 0)
        require(type(self.cache) is bool and type(self.logs) is bool)


@dataclass(frozen=True, slots=True)
class Use:
    subject: str
    project: str
    purpose: str
    mode: Action
    receiver: Receiver | None = None
    reviewer: Receiver | None = None

    def __post_init__(self):
        label(self.subject, self.project, self.purpose)
        require(
            type(self.mode) is Action
            and self.mode not in {Action.SEND, Action.JOINT, Action.PROVIDER_RETENTION}
        )
        if self.mode is Action.EXAMPLE:
            require(
                type(self.receiver) is Receiver
                and self.receiver.role in {"P01", "P03", "P05", "P07", "W04"}
            )
            require(
                type(self.reviewer) is Receiver and self.reviewer.role == "W01", "review_required"
            )
        else:
            require(self.reviewer is None)
            if self.mode is Action.COMPARE and self.receiver is not None:
                require(type(self.receiver) is Receiver and self.receiver.role == "L07")
            elif self.mode is Action.DISPLAY and self.receiver is not None:
                require(type(self.receiver) is Receiver and self.receiver.role in {"L05", "L06"})
            elif self.mode is Action.ANNOTATE:
                require(
                    type(self.receiver) is Receiver and self.receiver.role in {"L01", "L02", "L03"}
                )
            else:
                require(self.receiver is None)

    def needed(self):
        yield Action.READ, None
        if self.mode is Action.READ:
            return
        if self.mode is Action.EXAMPLE:
            yield Action.DISPLAY, self.receiver
            yield Action.JOINT, self.reviewer
        else:
            yield self.mode, self.receiver
            if self.mode is Action.COMPARE and self.receiver:
                yield Action.JOINT, self.receiver
        for endpoint in (self.receiver, self.reviewer):
            if endpoint:
                yield Action.SEND, endpoint
                if endpoint.retention_seconds or endpoint.cache or endpoint.logs:
                    yield Action.RETAIN, endpoint


@dataclass(frozen=True, slots=True)
class Rule:
    action: Action
    bounds: Window
    receiver: Receiver | None = None

    def __post_init__(self):
        require(
            type(self.action) is Action
            and self.action is not Action.EXAMPLE
            and type(self.bounds) is Window
        )
        require(self.receiver is None or type(self.receiver) is Receiver)
        if self.action is Action.PROVIDER_RETENTION:
            require(
                self.receiver is not None and self.receiver.retention_seconds is None,
                "external_retention",
            )


@dataclass(frozen=True, slots=True)
class Grant:
    name: str
    revision: int
    catalog: str
    subject: str
    project: str
    purpose: str
    start: datetime
    until: datetime
    evidence: str = field(repr=False)
    rules: tuple[Rule, ...]

    def __post_init__(self):
        label(self.name, self.subject, self.project, self.purpose)
        positive(self.revision)
        digest(self.catalog)
        digest(self.evidence)
        require(utc(self.start) < utc(self.until))
        require(
            type(self.rules) is tuple and self.rules and all(type(r) is Rule for r in self.rules)
        )

    @property
    def fingerprint(self):
        return fingerprint(asdict(self))


# Two independent annotation layouts for the fixed edition, one current L01 revision.
G16_WORKBOOKS = ("annotation_g16_main_v2_r2", "annotation_g16_seam_v2_r2")


def internal_annotation(grant: Grant, use: Use) -> bool:
    """Only the two workbooks for the immutable, project-written G16 text."""
    return (
        type(grant) is Grant
        and grant.catalog == "169164a94449eff666bd1c8695cc3afb0507b6510a8eedb782d8c996a14d4e2f"
        and grant.evidence == "4795b3cbc8273f97fad49ab72b3a34d2dc6de9faec56bad80c18976891d01277"
        and grant.name == grant.project == use.project
        and grant.project in G16_WORKBOOKS
        and grant.revision == 1
        and grant.subject == use.subject
        and grant.purpose == use.purpose == "summary"
        and use.mode is Action.ANNOTATE
        and use.reviewer is None
        and use.receiver is not None
        and use.receiver.role in {"L01", "L02", "L03"}
        and use.receiver.cache
        and use.receiver.logs
    )


def provider_retention(grant, use, bounds, endpoint):
    """An unspecified provider cap must be covered for each recipient and original span."""
    return endpoint in (use.receiver, use.reviewer) and (
        internal_annotation(grant, use)
        or any(
            rule.action is Action.PROVIDER_RETENTION
            and rule.receiver == endpoint
            and rule.bounds.covers(bounds)
            for rule in grant.rules
        )
    )


def authorize(grant: Grant, use: Use, bounds: Window, now: datetime) -> None:
    """Authorize one continuous interval. Never union disconnected grants or recipients."""
    require(type(grant) is Grant and type(use) is Use and type(bounds) is Window)
    require(grant.start <= utc(now) < grant.until, "not_current")
    require(
        (grant.subject, grant.project, grant.purpose) == (use.subject, use.project, use.purpose),
        "purpose_mismatch",
    )
    remaining = grant.until - now
    for endpoint in (use.receiver, use.reviewer):
        if endpoint and endpoint.retention_seconds is None:
            require(provider_retention(grant, use, bounds, endpoint), "external_retention")
        elif endpoint:
            require(
                endpoint.retention_seconds <= remaining.days * 86400 + remaining.seconds,
                "retention_overrun",
            )
    for action, endpoint in use.needed():
        require(
            any(
                r.action is action and r.receiver == endpoint and r.bounds.covers(bounds)
                for r in grant.rules
            ),
            "not_permitted",
        )


@dataclass(frozen=True, slots=True)
class Artifact:
    """Owned dependency. The opaque key never comes from user input or the model."""

    kind: str
    key: str
    sha256: str

    def __post_init__(self):
        require(self.kind in ("cache", "derived", "index", "backup", "original", "remote"))
        digest(self.key)
        digest(self.sha256)
