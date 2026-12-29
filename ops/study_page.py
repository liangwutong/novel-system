"""Convert a reviewed, digest-bound static UTF-8 passage. No URL access or rights issuance."""

import re
from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser

from novel.core.rights.policy import require


@dataclass(frozen=True)
class Mark:
    kind: str
    start: int
    end: int
    left: int
    right: int


@dataclass(frozen=True)
class Page:
    text: str = field(repr=False)
    marks: tuple[Mark, ...]


class _Passage(HTMLParser):
    """Byte boundaries on the source, code point boundaries in the display text."""

    def __init__(self, source, offset):
        super().__init__()
        self.source = source
        self.lines = [0, *(m.end() for m in re.finditer("\n", source))]
        self.byte = [offset]
        for char in source:
            self.byte.append(self.byte[-1] + len(char.encode()))
        self.stack = []
        self.marks = []
        self.output = []
        self.pos = 0

    def index(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def add(self, s):
        self.output.append(s)
        self.pos += len(s)

    def handle_starttag(self, tag, attrs):
        require(
            tag in {"p", "h1", "h2", "strong", "em", "span", "blockquote", "hr", "br", "img"},
            "unknown_markup",
        )
        attr = dict(attrs)
        require(
            not (set(attr) - {"class", "style", "id", "src", "alt"})
            and attr.get("style", "") in ("", "text-decoration: line-through;")
            and attr.get("class", "") in ("", "ruby", "rt", "image"),
            "unknown_markup",
        )
        i = self.index()
        kind = "strike" if attr.get("style") else attr.get("class") or tag
        if tag in ("p", "h1", "h2") and self.output:
            self.add("\n")
        if tag in ("br", "hr", "img"):
            left = self.pos
            if tag != "img":
                self.add("\n")
            self.marks.append(
                Mark(
                    kind, self.byte[i], self.byte[i + len(self.get_starttag_text())], left, self.pos
                )
            )
            return
        self.stack.append((tag, kind, self.byte[i], self.pos))

    def handle_startendtag(self, tag, attrs):
        require(tag in ("br", "hr", "img"), "unknown_markup")
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        require(self.stack and self.stack[-1][0] == tag, "broken_markup")
        _, kind, start, left = self.stack.pop()
        end = self.source.index(">", self.index()) + 1
        self.marks.append(Mark(kind, start, self.byte[end], left, self.pos))

    def handle_data(self, data):
        if not data.strip() and (not self.stack or self.stack[-1][0] == "blockquote"):
            return
        require(bool(self.stack), "outside_block")
        # Source pretty-printing after a break is not another line break.
        if self.output and self.output[-1] == "\n":
            data = data.removeprefix("\n")
        if data:
            self.add(data)


def page_text(raw: bytes, digest: str, start: int, end: int) -> Page:
    """Offsets are supplied by a custodian after checking the visible page and its end."""
    require(sha256(raw).hexdigest() == digest and 0 <= start < end <= len(raw), "page_changed")
    try:
        s = raw[start:end].decode("utf-8")
    except UnicodeDecodeError:
        require(False, "invalid_encoding")
    require("<!" not in s and "<?" not in s, "unknown_markup")
    parser = _Passage(s, start)
    parser.feed(s)
    parser.close()
    text = "".join(parser.output)
    require(
        not parser.stack and text.strip() and not re.search("[\u0000\ufffd\ue000-\uf8ff]", text),
        "incomplete_text",
    )
    return Page(text, tuple(sorted(parser.marks, key=lambda m: m.start)))
