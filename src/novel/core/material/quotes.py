"""Exact, edition-bound references over saved UTF-8 text, without normalization."""

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from .model import (
    Kind,
    MaterialError,
    MaterialReader,
    Source,
    Status,
    Stored,
    check,
    digest,
    identifier,
    number,
)


def _utf8(text: str) -> bytes:
    check(type(text) is str, "invalid_text")
    try:
        return text.encode("utf-8")
    except UnicodeError:
        pass
    raise MaterialError("invalid_text")


def _hash(text: str) -> str:
    return hashlib.sha256(_utf8(text)).hexdigest()


@dataclass(frozen=True, slots=True)
class Paragraph:
    number: int
    start: int
    end: int
    location: str = field(repr=False)
    sha256: str


@dataclass(frozen=True, slots=True)
class Span:
    paragraph: int
    start: int
    end: int

    def __post_init__(self):
        number(self.paragraph, 1)
        number(self.start)
        number(self.end, self.start)


@dataclass(frozen=True, slots=True)
class Citation:
    source: Source
    original_sha256: str
    text_sha256: str
    spans: tuple[Span, ...]
    quote: str = field(repr=False)
    sha256: str

    def __post_init__(self):
        check(type(self.source) is Source, "invalid_reference")
        digest(self.original_sha256)
        digest(self.text_sha256)
        digest(self.sha256)
        check(
            type(self.spans) is tuple
            and bool(self.spans)
            and all(type(span) is Span for span in self.spans),
            "invalid_spans",
        )
        check(self.sha256 == _hash(self.quote), "quote_mismatch")


@dataclass(frozen=True, slots=True)
class Matches:
    candidates: tuple[Citation, ...]

    @property
    def status(self) -> Status:
        if not self.candidates:
            return Status.EMPTY
        return Status.OK if len(self.candidates) == 1 else Status.AMBIGUOUS

    def unique(self) -> Citation:
        check(self.status is Status.OK, "not_unique")
        return self.candidates[0]


@dataclass(frozen=True, slots=True)
class TextVersion:
    original: Stored
    text: Stored
    _content: str = field(repr=False)
    locations: tuple[str, ...] | None = field(default=None, repr=False)
    paragraphs: tuple[Paragraph, ...] = field(init=False, repr=False)
    _starts: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self):
        check(
            type(self.original) is Stored
            and self.original.kind is Kind.ORIGINAL
            and type(self.text) is Stored
            and self.text.kind is Kind.TEXT
            and self.text.source == self.original.source,
            "source_mismatch",
        )
        self.text.verify(_utf8(self._content))
        if self.locations is not None:
            check(
                type(self.locations) is tuple
                and all(type(item) is str and bool(item) for item in self.locations),
                "invalid_locations",
            )
        result = []
        # Only physical line endings split paragraphs. Preserve their exact bytes.
        for match in re.finditer(r"([^\r\n]*)(?:\r\n?|\n|$)", self._content):
            if match.start() == len(self._content):
                break
            start, end = match.span(1)
            n = len(result) + 1
            location = f"offset:{start}"
            if self.locations is not None:
                check(n <= len(self.locations), "invalid_locations")
                location = self.locations[n - 1]
            result.append(Paragraph(n, start, end, location, _hash(match[1])))
        check(self.locations is None or len(self.locations) == len(result), "invalid_locations")
        object.__setattr__(self, "paragraphs", tuple(result))
        object.__setattr__(self, "_starts", tuple(p.start for p in result))

    @classmethod
    def from_stored(
        cls,
        original: Stored,
        text: Stored,
        data: bytes,
        *,
        locations: tuple[str, ...] | None = None,
    ) -> "TextVersion":
        """Use an already verified original and the exact bytes of its reading version."""
        check(type(data) is bytes, "invalid_text")
        try:
            content = data.decode("utf-8")
        except UnicodeError:
            pass
        else:
            return cls(original, text, content, locations)
        raise MaterialError("invalid_text")

    @classmethod
    def load(
        cls,
        reader: MaterialReader,
        original: Stored,
        text: Stored,
        *,
        locations: tuple[str, ...] | None = None,
    ) -> "TextVersion":
        check(
            type(original) is Stored
            and type(text) is Stored
            and original.source == text.source
            and original.kind is Kind.ORIGINAL
            and text.kind is Kind.TEXT,
            "source_mismatch",
        )
        original.verify(reader.read(original))
        return cls.from_stored(original, text, reader.read(text), locations=locations)

    def _paragraph(self, index: int) -> Paragraph:
        number(index, 1)
        check(index <= len(self.paragraphs), "unknown_paragraph")
        return self.paragraphs[index - 1]

    def _coordinates(self, spans: tuple[Span, ...]) -> tuple[int, int]:
        check(type(spans) is tuple and bool(spans), "invalid_spans")
        for i, span in enumerate(spans):
            check(type(span) is Span, "invalid_span")
            p = self._paragraph(span.paragraph)
            length = p.end - p.start
            check(span.end <= length, "invalid_span")
            if i:
                check(
                    span.paragraph == spans[i - 1].paragraph + 1 and span.start == 0,
                    "discontinuous_span",
                )
            if i < len(spans) - 1:
                check(span.end == length, "discontinuous_span")
        first, last = spans[0], spans[-1]
        check(first.start < first.end and last.start < last.end, "empty_edge")
        start = self._starts[first.paragraph - 1] + first.start
        end = self._starts[last.paragraph - 1] + last.end
        return start, end

    def cite(self, spans: tuple[Span, ...]) -> Citation:
        start, end = self._coordinates(spans)
        quote = self._content[start:end]
        return Citation(
            self.text.source, self.original.sha256, self.text.sha256, spans, quote, _hash(quote)
        )

    def excerpt(self, first: int, start: int, last: int, end: int) -> Citation:
        """Read a continuous closed-open range, preserving every intervening line ending."""
        self._paragraph(first)
        self._paragraph(last)
        check(first <= last, "discontinuous_span")
        return self.cite(
            tuple(
                Span(
                    p.number,
                    start if p.number == first else 0,
                    end if p.number == last else p.end - p.start,
                )
                for p in self.paragraphs[first - 1 : last]
            )
        )

    def verify(self, citation: Citation) -> str:
        check(
            type(citation) is Citation and citation == self.cite(citation.spans), "quote_mismatch"
        )
        return citation.quote

    def locate(
        self,
        paragraph: int,
        quote: str,
        *,
        before: str = "",
        after: str = "",
        within: Citation | None = None,
    ) -> Matches:
        """Find every exact occurrence starting in this paragraph, including overlaps."""
        number(paragraph, 1)
        for part in (quote, before, after):
            _utf8(part)
        check(bool(quote) and quote[0] not in "\r\n" and quote[-1] not in "\r\n", "invalid_quote")
        lower, upper = 0, len(self._content)
        if within is not None:
            self.verify(within)
            lower, upper = self._coordinates(within.spans)
            if not within.spans[0].paragraph <= paragraph <= within.spans[-1].paragraph:
                return Matches(())
        p = self._paragraph(paragraph)
        needle = before + quote + after
        cursor = max(lower, p.start - len(before))
        limit = min(upper, p.end + len(quote) + len(after) - 1)
        found = []
        while (offset := self._content.find(needle, cursor, limit)) >= 0:
            start = offset + len(before)
            end = start + len(quote)
            last = bisect_right(self._starts, end - 1)
            found.append(
                self.excerpt(paragraph, start - p.start, last, end - self._starts[last - 1])
            )
            cursor = offset + 1
        return Matches(tuple(found))


@dataclass(frozen=True, slots=True)
class AliasTable:
    """One immutable list of the material aliases actually visible in a single call."""

    call_id: str
    entries: tuple[tuple[str, Citation], ...]

    def __post_init__(self):
        identifier(self.call_id)
        check(type(self.entries) is tuple, "invalid_aliases")
        assigned = set()
        for entry in self.entries:
            check(type(entry) is tuple and len(entry) == 2, "invalid_aliases")
            alias, excerpt = entry
            identifier(alias)
            check(alias not in assigned and type(excerpt) is Citation, "invalid_aliases")
            assigned.add(alias)

    def resolve(self, call_id: str, alias: str) -> Citation:
        identifier(call_id)
        identifier(alias)
        check(self.call_id == call_id, "wrong_call")
        for key, excerpt in self.entries:
            if alias == key:
                return excerpt
        raise MaterialError("unknown_alias")

    def locate(
        self,
        call_id: str,
        alias: str,
        version: TextVersion,
        paragraph: int,
        quote: str,
        *,
        before: str = "",
        after: str = "",
    ) -> Matches:
        excerpt = self.resolve(call_id, alias)
        return version.locate(paragraph, quote, before=before, after=after, within=excerpt)
