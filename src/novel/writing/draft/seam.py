"""Conservative cut for a saved, length-limited W04 response."""

from novel.gateway.dispatch.journal import Saved
from novel.prompts import RoundKey
from novel.writing.receive import Scene, accepts, count

_PAIRS = dict(zip("“‘「『（(《【[", "”’」』）)》】]", strict=True))
_QUOTES = '”’」』"'


def _cut(text: str) -> int:
    """Last sentence boundary outside unclosed dialogue, titles and asides."""
    closers = []
    end = 0
    terminal = False
    for i, ch in enumerate(text, 1):
        if ch in _PAIRS:
            closers.append(_PAIRS[ch])
            terminal = False
        elif ch == '"' and (not closers or closers[-1] != '"'):
            closers.append(ch)
            terminal = False
        elif ch in _PAIRS.values() or ch == '"':
            if not closers or ch != closers.pop():
                return 0
            terminal = terminal and ch in _QUOTES
        elif not ch.isspace():
            terminal = ch in "。！？!?"
        if terminal and not closers:
            end = i
    return end


def prefix(scene: Scene, saved: Saved) -> str:
    """An empty result calls for restarting this scene, never for guessing a seam."""
    response = saved.result
    reply = response.reply
    if not (
        saved.key == scene.key == RoundKey("W04")
        and saved.status == response.status == "truncated"
        and reply
        and reply.finish_reason == "length"
    ):
        return ""
    return _retained(scene, reply.content)


def _retained(scene: Scene, text: str) -> str:
    # Check the entire fragment for a second answer, even in the discarded tail.
    if not accepts(text, scene):
        return ""
    kept = text[: _cut(text)]
    return kept if count(kept) else ""


def join(scene: Scene, kept: str, rest: str) -> str:
    """Two different responses have no common byte cursor. Keep deliberate repetitions."""
    # Do not append a replay of the entire retained passage. No fuzzy trimming
    # of a deliberate repeated line, and no second continuation round.
    if kept and rest.startswith(kept) and rest != kept:
        raise ValueError("replayed_prefix")
    text = kept + rest
    if not accepts(rest, scene) or not accepts(text, scene):
        raise ValueError("invalid_join")
    return text
