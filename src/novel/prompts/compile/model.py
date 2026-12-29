"""Frozen inputs and outputs. An assembled prompt never grants dispatch rights."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace

from novel.core.material import Citation, RecordRef
from novel.core.rights import Reader, Reading, Receiver, Selection, Use
from novel.prompts import RoundKey, Route, Template


@dataclass(frozen=True, slots=True)
class Block:
    slot: str
    text: str = field(repr=False)
    source: RecordRef | Citation | RoundKey
    scope: str = "visible"
    cutoff: int = 0
    moment: int = 0
    audience: tuple[str, ...] | None = None
    purpose: str | None = None
    subjects: tuple[str, ...] = field(default=(), repr=False)
    reason: str | None = field(default=None, repr=False)
    trim: str = "keep"


@dataclass(frozen=True, slots=True)
class External:
    reader: Reader = field(repr=False)
    use: Use
    selections: tuple[Selection, ...] = field(repr=False)
    question: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Budget:
    service_limit: int | None = None
    effective_limit: int | None = None
    counter: Callable[[Route, str], int] | None = None


@dataclass(frozen=True, slots=True)
class Usage:
    """Conservative input estimate and output reservation, never a provider receipt."""

    window: int
    margin: int
    output: int
    instructions: int
    wrapper: int
    tools: int  # Subtotal within blocks, never charged twice.
    format: int
    blocks: tuple[int, ...]

    @property
    def input_tokens(self):
        return self.instructions + self.wrapper + self.format + sum(self.blocks)

    @property
    def fits(self):
        return self.input_tokens + self.margin + self.output <= self.window


@dataclass(frozen=True, slots=True)
class Fit:
    """Net T02 changes, after restoring any local blocks when the reading shrinks."""

    offered_local: int
    filtered_or_duplicate: int
    seam_overlap: int
    blocks_before: int
    blocks_after: int
    input_before: int
    removed_summary: int
    removed_old: int
    external_before: int
    external_after: int
    removed_second_source: int
    removed_example: int
    removed_question: int

    def __post_init__(self):
        require(all(type(n) is int and n >= 0 for n in asdict(self).values()), "fit_counts")

    @classmethod
    def count(cls, offered, visible, original, items, initial, secondary):
        def removed(trim):
            return sum(b.trim == trim for b in original) - sum(b.trim == trim for b in items)

        def external(batch):
            return sum(b.scope == "external" for b in batch)

        def question(batch):
            return sum(b.scope == "question" and b.slot == "阅读问题" for b in batch)

        local = sum(b.scope not in ("external", "question", "tools") for b in original)
        before, after = external(original), external(items)
        return cls(
            len(offered),
            len(offered) - len(visible),
            len(visible) - local,
            len(original),
            len(items),
            initial,
            removed("summary"),
            removed("old"),
            before,
            after,
            secondary,
            before - after - secondary,
            question(original) - question(items),
        )


class CompileError(ValueError):
    """Safe code and optional counts for splitting a responsibility range."""

    def __init__(self, code: str, usage: Usage | None = None):
        self.usage = usage
        super().__init__(code)


def require(test, code):
    if not test:
        raise CompileError(code)


@dataclass(frozen=True, slots=True)
class Compiled:
    template: Template
    system: str = field(repr=False)
    user: str = field(repr=False)
    manifest: tuple[Block, ...] = field(repr=False)
    reading: Reading | None = field(repr=False)
    tools: tuple[str, ...]
    usage: Usage
    receiver: Receiver
    purpose: str
    cutoff: int
    moment: int
    request_fingerprint: str
    output_format: str = field(repr=False)
    fit: Fit | None = field(default=None, repr=False, compare=False)

    def selected_external(self, offer: External) -> External | None:
        """Only the ranges and optional question that actually reached this prompt."""
        if self.reading is None:
            return None
        question = next((b.text for b in self.manifest if b.slot == "阅读问题"), None)
        return replace(offer, selections=self.reading.selections, question=question)

    @property
    def fingerprint(self):
        envelope = {
            "request": self.request_fingerprint,
            "template": self.template.digest,
            "receiver": asdict(self.receiver),
            "purpose": self.purpose,
            "cutoff": self.cutoff,
            "moment": self.moment,
            "tools": self.tools,
            "format": self.output_format,
            "system": self.system,
            "user": self.user,
            "reading": self.reading.fingerprint if self.reading else None,
            "blocks": [asdict(b) for b in self.manifest],
        }
        return hashlib.sha256(canonical(envelope).encode()).hexdigest()


def canonical(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
