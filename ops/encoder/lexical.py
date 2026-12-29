"""C04 and G06 use no network, downloaded models, private corpus, or managed runtime."""

import re
from contextlib import AbstractContextManager
from hashlib import sha256
from math import hypot, isclose
from pathlib import Path

from .worker import DIM, Encoder, EncoderError, features

__all__ = ["Encoder", "EncoderError", "Reranker", "probe"]

_ROLES = re.compile(r"行动者[是为]?([^，。\n]+)，对象[是为]?([^，。\n]+)")
_WINDOW = 1024


def _affinity(query, text):
    candidate = features(text)
    norm = hypot(*query.values())
    # Work on the actual feature names so that hash collisions do not earn rank credit.
    common = [k for k in query if k in candidate]
    coverage = sum(query[k] ** 2 for k in common) / norm**2
    cosine = sum(query[k] * candidate[k] for k in common) / norm / hypot(*candidate.values())
    return (coverage + cosine) / 2


def _order(roles, quote):
    """Small word-order cue. Only verified C03 direction evidence can veto a candidate."""
    if roles:
        a, b = roles.groups()
        if a != b and quote.count(a) == quote.count(b) == 1:
            return 0.08 if quote.index(a) < quote.index(b) else -0.08
    return 0.0


def _score(question, query, description, quote):
    from novel.library.rank import Score

    if type(quote) is not str or type(description) is not str or not quote.strip():
        raise EncoderError("empty_pair")
    remaining = _WINDOW - len(question) - 1
    if remaining < 1:
        raise EncoderError("input_too_long")
    if len(quote) + len(description) + bool(description) > remaining:
        description = description[: min(192, max(0, remaining - 2))]
        if not quote[: remaining - len(description) - 1].strip():
            description = ""
    q = quote[: remaining - len(description) - bool(description)]
    if not q.strip():
        raise EncoderError("input_too_long")
    text = description + "\n" + q if description else q
    # Overlap windows so that a local scene is not diluted by an unrelated preamble.
    local = max(_affinity(query, q[start : start + 128]) for start in range(0, len(q), 96))
    score = 0.65 * _affinity(query, text) + 0.35 * local + _order(_ROLES.search(question), q)
    return Score(score, len(question) + 1 + len(text), len(description), len(q))


class Reranker(AbstractContextManager):
    version = sha256(Encoder.version.encode() + Path(__file__).read_bytes()).hexdigest()

    def __init__(self):
        check = self.score("归还物件", (("", "他交回了物件。"), ("", "太阳落山了。")))
        if check.items[0].logit <= check.items[1].logit:
            raise EncoderError("rank_mismatch")

    def score(self, question, choices):
        from novel.library.rank import Batches

        if type(question) is not str or not question.strip():
            raise EncoderError("empty_pair")
        if len(question) > _WINDOW - 2:
            raise EncoderError("input_too_long")
        query = features(question)
        return Batches(self.version, tuple(_score(question, query, d, q) for d, q in choices))

    def __exit__(self, *_):
        pass


def probe() -> str:
    with Encoder() as encoder:
        (row,) = encoder.encode(("船灯回到了渡口。",))
        if len(row) != DIM or not isclose(hypot(*row), 1):
            raise EncoderError("invalid_vector")
        return encoder.version
