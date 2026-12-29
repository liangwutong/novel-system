"""Internal v1 envelopes. Their wire format is never a model or library prompt."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from types import MappingProxyType

from .model import Domain, MaterialError, Source, Status, check, digest, identifier, number

# Count containers, including the payload object. Check before recursing or encoding.
_MAX_PAYLOAD_DEPTH = 64


def _freeze(value, depth=1):
    if type(value) in (dict, MappingProxyType, list, tuple):
        check(depth <= _MAX_PAYLOAD_DEPTH, "payload_too_deep")
    if type(value) in (dict, MappingProxyType):
        check(all(type(k) is str for k in value), "invalid_field")
        return MappingProxyType({k: _freeze(v, depth + 1) for k, v in value.items()})
    if type(value) in (list, tuple):
        return tuple(_freeze(v, depth + 1) for v in value)
    check(type(value) in (type(None), str, bool, int, float), "invalid_value")
    return value


def _encode(value) -> bytes:
    def plain(obj):
        if type(obj) is MappingProxyType:
            return dict(obj)
        raise TypeError

    try:
        return json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
            default=plain,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError, OverflowError):
        pass
    raise MaterialError("invalid_encoding")


def _pairs(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate_field")
    return result


def _schema(obj, kind):
    check(type(obj) is dict and obj.keys() == {f.name for f in fields(kind)}, "wrong_fields")
    return obj


def _decode(data: bytes, kind):
    check(type(data) is bytes, "invalid_encoding")
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except MaterialError:
        raise
    except RecursionError:
        reason = "payload_too_deep" if kind is Request else "invalid_encoding"
    except ValueError:
        reason = "invalid_encoding"
    else:
        return _schema(obj, kind)
    raise MaterialError(reason)


def _protocol(version: int):
    check(type(version) is int and version == 1, "unsupported_protocol")


@dataclass(frozen=True, slots=True)
class Versions:
    book_id: str
    snapshot_id: str
    commission: int
    last_chapter: int
    memory: int
    plan: int
    instruction: int
    permission: int
    service: int

    def __post_init__(self):
        identifier(self.book_id)
        identifier(self.snapshot_id)
        for value in (
            self.commission,
            self.last_chapter,
            self.memory,
            self.plan,
            self.instruction,
            self.permission,
            self.service,
        ):
            number(value)

    def matches(self, actual: "Versions", dependencies: frozenset[str] | None = None) -> bool:
        """Compare the entire snapshot for replay or an explicit set for new work."""
        check(type(actual) is Versions, "invalid_snapshot")
        if dependencies is None:
            return self == actual
        possible = {f.name for f in fields(self)} - {"book_id", "snapshot_id"}
        check(
            type(dependencies) is frozenset and 0 < len(dependencies) and dependencies <= possible,
            "invalid_dependencies",
        )
        return self.book_id == actual.book_id and all(
            getattr(self, name) == getattr(actual, name) for name in dependencies
        )


@dataclass(frozen=True, slots=True)
class Request:
    book_id: str
    run_id: str
    task_id: int
    request_id: str
    expected: Versions
    payload: Mapping = field(repr=False)
    parent: int | None = None
    branch: str | None = None
    protocol: int = 1

    def __post_init__(self):
        _protocol(self.protocol)
        identifier(self.book_id)
        identifier(self.run_id)
        identifier(self.request_id)
        number(self.task_id, 1)
        if self.parent is not None:
            number(self.parent, 1)
            check(self.parent != self.task_id, "self_parent")
        if self.branch is not None:
            identifier(self.branch)
        check(
            type(self.expected) is Versions and self.expected.book_id == self.book_id, "wrong_book"
        )
        check(type(self.payload) in (dict, MappingProxyType), "invalid_payload")
        try:
            frozen = _freeze(self.payload)
        except RecursionError:
            raise MaterialError("payload_too_deep") from None
        _encode(frozen)
        object.__setattr__(self, "payload", frozen)

    def to_bytes(self) -> bytes:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["expected"] = asdict(self.expected)
        return _encode(data)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.to_bytes()).hexdigest()

    @classmethod
    def from_bytes(cls, data: bytes) -> "Request":
        obj = _decode(data, cls)
        obj["expected"] = Versions(**_schema(obj["expected"], Versions))
        return cls(**obj)


@dataclass(frozen=True, slots=True)
class RecordRef:
    """Immutable business result, e.g. a receipt. Cannot be used as a text source."""

    book_id: str
    category: str
    local_id: int
    revision: int

    def __post_init__(self):
        identifier(self.book_id)
        identifier(self.category)
        number(self.local_id, 1)
        number(self.revision)


def _ref(obj) -> Source | RecordRef:
    if type(obj) is dict and "domain" in obj:
        _schema(obj, Source)
        check(type(obj["domain"]) is str and obj["domain"] in Domain, "invalid_domain")
        obj["domain"] = Domain(obj["domain"])
        return Source(**obj)
    return RecordRef(**_schema(obj, RecordRef))


@dataclass(frozen=True, slots=True)
class Response:
    request_id: str
    request_fingerprint: str = field(kw_only=True)
    status: Status
    actual: Versions
    outputs: tuple[Source | RecordRef, ...] = ()
    error: str | None = None
    missing: tuple[str, ...] = ()
    protocol: int = 1

    def __post_init__(self):
        _protocol(self.protocol)
        identifier(self.request_id)
        digest(self.request_fingerprint)
        check(type(self.status) is Status and type(self.actual) is Versions, "invalid_response")
        check(type(self.outputs) is tuple and type(self.missing) is tuple, "invalid_output")
        if self.error is not None:
            identifier(self.error)
        for key in self.missing:
            identifier(key)
        for item in self.outputs:
            if type(item) is Source:
                check(
                    item.domain is not Domain.EXTERNAL and item.owner_id == self.actual.book_id,
                    "wrong_book",
                )
            else:
                check(type(item) is RecordRef and item.book_id == self.actual.book_id, "wrong_book")
        size = len(self.outputs)
        check(size == len(set(self.outputs)), "duplicate_output")
        check(
            {
                Status.OK: size > 0,
                Status.EMPTY: size == 0,
                Status.AMBIGUOUS: size >= 2,
            }.get(self.status, size == 0),
            "invalid_output",
        )
        failure = self.status in (Status.STALE, Status.DENIED, Status.TIMEOUT, Status.UNAVAILABLE)
        check(failure == (self.error is not None), "invalid_error")
        check((self.status is Status.PENDING) == bool(self.missing), "invalid_missing")

    @classmethod
    def for_request(
        cls,
        request: Request,
        status: Status,
        outputs: tuple[Source | RecordRef, ...] = (),
        error: str | None = None,
        *,
        missing: tuple[str, ...] = (),
        actual: Versions | None = None,
    ) -> "Response":
        check(type(request) is Request, "unmatched_request")
        reply = cls(
            request.request_id,
            status,
            request.expected if actual is None else actual,
            outputs,
            error,
            missing,
            request_fingerprint=request.fingerprint,
        )
        reply.check_request(request)
        return reply

    def to_bytes(self) -> bytes:
        return _encode(asdict(self))

    @classmethod
    def from_bytes(cls, data: bytes) -> "Response":
        obj = _decode(data, cls)
        obj["actual"] = Versions(**_schema(obj["actual"], Versions))
        check(type(obj["status"]) is str and obj["status"] in Status, "invalid_status")
        obj["status"] = Status(obj["status"])
        check(type(obj["outputs"]) is list and type(obj["missing"]) is list, "invalid_output")
        obj["outputs"] = tuple(_ref(item) for item in obj["outputs"])
        obj["missing"] = tuple(obj["missing"])
        return cls(**obj)

    def check_request(self, request: Request) -> None:
        check(
            type(request) is Request
            and self.request_id == request.request_id
            and self.request_fingerprint == request.fingerprint,
            "unmatched_request",
        )
        check(self.actual.book_id == request.book_id, "wrong_book")
        if self.status is not Status.STALE:
            check(request.expected.matches(self.actual), "stale_snapshot")
        for output in self.outputs:
            if type(output) is Source:
                output.check_scope(request.book_id, branch=request.branch)

    def model_notice(self) -> str:
        check(self.status is Status.DENIED, "not_a_denial")
        return "无可用依据"
