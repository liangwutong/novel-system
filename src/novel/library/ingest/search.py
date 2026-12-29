"""A transient index projection of a single authorized range, with reverse offsets."""

import unicodedata
from dataclasses import dataclass, field

from novel.core.rights import Window
from novel.core.rights.policy import require


@dataclass(frozen=True, slots=True)
class Chunk:
    version: str
    text: str = field(repr=False)
    offsets: tuple[tuple[int, int], ...] = field(repr=False)

    def window(self, start: int, end: int) -> Window:
        require(
            type(start) is type(end) is int and 0 <= start < end <= len(self.text), "invalid_hit"
        )
        first, left = self.offsets[start]
        last, right = self.offsets[end - 1]
        return Window(first, left, last, right + 1)


def comparison_char(ch: str) -> str:
    """Apply just width unification and punctuation/space exclusion, one codepoint at a time."""
    if "！" <= ch <= "￮":
        # Take only the width mapping. Recursive compatibility folding can expand a mark.
        mapping = unicodedata.decomposition(ch).split()
        if mapping and mapping[0] in ("<wide>", "<narrow>"):
            ch = chr(int(mapping[1], 16))
    if ch.isspace() or unicodedata.category(ch).startswith("P"):
        return ""
    return ch


def project(version, locations, citation, fold):
    require(
        all(
            type(k) is str and len(k) == 1 and type(v) is str and len(v) == 1
            for k, v in fold.items()
        ),
        "invalid_fold",
    )
    chunks, text, offsets = [], [], []

    def flush():
        if text:
            chunks.append(Chunk(version, "".join(text), tuple(offsets)))
            text.clear()
            offsets.clear()

    cursor = 0
    for span in citation.spans:
        n = span.paragraph
        end = cursor + span.end - span.start
        if locations[n - 1].kind != "body":
            flush()
        else:
            for i, ch in enumerate(citation.quote[cursor:end], span.start):
                ch = comparison_char(ch)
                if not ch:
                    continue
                text.append(fold.get(ch, ch))
                offsets.append((n, i))
        cursor = end + (2 if citation.quote.startswith("\r\n", end) else 1)
    flush()
    return tuple(chunks)
