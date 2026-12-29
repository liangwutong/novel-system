"""Document and query text use one immutable local lexicon."""

import re
from dataclasses import dataclass, field

from novel.core.rights.policy import fingerprint, require

_HAN = r"[\u3400-\u9fff\U00020000-\U000323af]"
_RUN = re.compile(_HAN + r"+|[A-Za-z0-9]+")


@dataclass(frozen=True, slots=True)
class Lexicon:
    words: tuple[str, ...] = field(repr=False)
    version: str = field(init=False)
    _width: int = field(init=False, repr=False)
    _lookup: frozenset[str] = field(init=False, repr=False)

    def __post_init__(self):
        require(
            type(self.words) is tuple
            and all(
                type(x) is str and _RUN.fullmatch(x) and len(x.encode()) < 2047 for x in self.words
            ),
            "invalid_lexicon",
        )
        words = tuple(sorted({x.lower() for x in self.words}))
        object.__setattr__(self, "words", words)
        object.__setattr__(self, "_lookup", frozenset(words))
        object.__setattr__(self, "_width", max(map(len, words), default=0))
        object.__setattr__(self, "version", fingerprint(["han-bigram-v1", words]))

    def tokens(self, text):
        terms = []
        for raw in _RUN.findall(text):
            if raw.isascii():
                terms.extend(raw[i : i + 1000].lower() for i in range(0, len(raw), 1000))
                continue
            i = unknown = 0
            while i < len(raw):
                end = min(i + self._width, len(raw))
                while end > i and raw[i:end] not in self._lookup:
                    end -= 1
                if end == i:
                    i += 1
                    continue
                terms.extend(raw[j : j + 2] for j in range(unknown, i - 1))
                terms.append(raw[i:end])
                unknown = i = end
            terms.extend(raw[j : j + 2] for j in range(unknown, len(raw) - 1))
        return tuple(terms)


def _anonymous(text, names):
    roles = {name.original: f"角色{name.person}" for name in names.values()}
    if not roles:
        return text
    pattern = "|".join(map(re.escape, sorted(roles, key=len, reverse=True)))
    return re.sub(pattern, lambda m: roles[m[0]], text)


def event_text(event, names):
    """Local C03 mention numbers select canonical people, preserving actor → target."""
    actor = names[event.actor]
    subject = f"角色{actor.person}"
    target = (
        f"角色{names[event.target_name].person}"
        if event.target_name
        else _anonymous(event.target, names)
    )
    pieces = [f"行动者{subject}，对象{target}"]
    for label, value in (
        ("所求", event.goal),
        ("限制", event.obstacle),
        ("选择", event.choice),
        ("后果", event.result),
    ):
        if value:
            pieces.append(label + _anonymous(value, names))
    return "。".join(pieces)
