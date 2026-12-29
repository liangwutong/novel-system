"""Shared material identity and ports. Storage backends are wired by bootstrap."""

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class MaterialError(ValueError):
    """A stable diagnostic code. Never put submitted data in the message."""


def check(condition: bool, code: str) -> None:
    if not condition:
        raise MaterialError(code)


def identifier(value: object) -> None:
    check(
        type(value) is str
        and re.fullmatch(r"[a-zA-Z0-9一-鿿][a-zA-Z0-9一-鿿_-]{0,95}", value) is not None,
        "invalid_identifier",
    )


def number(value: object, minimum: int = 0) -> None:
    check(type(value) is int and minimum <= value < 2**63, "invalid_number")


def digest(value: object) -> None:
    check(type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None, "invalid_digest")


class Domain(StrEnum):
    COMMISSION = "commission"
    CANDIDATE = "candidate"
    FINAL = "final"
    EXTERNAL = "external"


class Kind(StrEnum):
    ORIGINAL = "original"
    TEXT = "text"


class Status(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    AMBIGUOUS = "ambiguous"
    DENIED = "denied"
    STALE = "stale"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    PENDING = "pending"


@dataclass(frozen=True, slots=True)
class Source:
    domain: Domain
    owner_id: str
    local_id: int
    revision: int
    branch: str | None = None

    def __post_init__(self):
        check(type(self.domain) is Domain, "invalid_domain")
        identifier(self.owner_id)
        number(self.local_id, 1)
        number(self.revision)
        if self.domain is Domain.CANDIDATE:
            identifier(self.branch)
        else:
            check(self.branch is None, "unexpected_branch")

    def check_scope(
        self, book_id: str, *, branch: str | None = None, final_evidence: bool = False
    ) -> None:
        """Check identity and provenance only. No rights are conferred by a reference."""
        identifier(book_id)
        check(self.domain is not Domain.EXTERNAL and self.owner_id == book_id, "wrong_book")
        if self.domain is Domain.CANDIDATE:
            check(self.branch == branch, "wrong_branch")
        if final_evidence:
            check(self.domain is Domain.FINAL, "not_final")


@dataclass(frozen=True, slots=True)
class Stored:
    source: Source
    kind: Kind
    address: str
    sha256: str
    size: int

    def __post_init__(self):
        check(type(self.source) is Source and type(self.kind) is Kind, "invalid_reference")
        # The address is an opaque relative key. Readers still bind it to trusted storage.
        check(
            type(self.address) is str
            and all(
                re.fullmatch(r"[a-zA-Z0-9一-鿿_-][a-zA-Z0-9一-鿿._-]*", part)
                for part in self.address.split("/")
            ),
            "invalid_address",
        )
        digest(self.sha256)
        number(self.size)

    def verify(self, data: bytes) -> None:
        check(
            type(data) is bytes
            and len(data) == self.size
            and hashlib.sha256(data).hexdigest() == self.sha256,
            "content_mismatch",
        )


class MaterialReader(Protocol):
    def read(self, ref: Stored) -> bytes: ...


class MaterialStore(MaterialReader, Protocol):
    def put(self, source: Source, kind: Kind, data: bytes) -> Stored: ...
