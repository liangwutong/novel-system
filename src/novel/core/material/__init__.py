"""Versioned material contracts. Adapters are imported explicitly by bootstrap."""

from .messages import RecordRef, Request, Response, Versions
from .model import (
    Domain,
    Kind,
    MaterialError,
    MaterialReader,
    MaterialStore,
    Source,
    Status,
    Stored,
)
from .quotes import AliasTable, Citation, Matches, Paragraph, Span, TextVersion

__all__ = [
    "AliasTable",
    "Citation",
    "Domain",
    "Kind",
    "Matches",
    "MaterialError",
    "MaterialReader",
    "MaterialStore",
    "Paragraph",
    "RecordRef",
    "Request",
    "Response",
    "Source",
    "Span",
    "Status",
    "Stored",
    "TextVersion",
    "Versions",
]
