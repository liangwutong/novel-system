"""The production local stack is explicit. No automatic lexical fallback."""

from hashlib import sha256
from math import hypot, isfinite

from .semantic import SemanticEncoder, SemanticReranker
from .worker import EncoderError

__all__ = ["Encoder", "EncoderError", "Reranker", "probe", "SemanticEncoder", "SemanticReranker"]

Reranker = SemanticReranker


class Encoder(SemanticEncoder):
    """Encode indivisible query/event units. C04/H01 passages keep their individual windows."""

    def __init__(self):
        super().__init__()
        self.version = sha256((self.version + "/unit-token-mean-v1").encode()).hexdigest()

    def encode(self, texts):
        try:
            return super().encode(texts)
        except EncoderError as exc:
            # The worker checks *all* lengths before starting inference.
            if str(exc) != "input_too_long":
                raise
        spans = self.split(texts)
        return tuple(self._unit(t, windows) for t, windows in zip(texts, spans, strict=True))

    def _unit(self, text, windows):
        parts = [(text[i:j], n) for i, j, n in windows if text[i:j].strip()]
        if not parts:
            raise EncoderError("empty_input")
        rows = super().encode(tuple(t for t, _ in parts))
        if len(rows) == 1:
            return rows[0]
        total = [0.0] * 1024
        for vector, (_, tokens) in zip(rows, parts, strict=True):
            for i, value in enumerate(vector):
                total[i] += value * max(1, tokens - 2)
        norm = hypot(*total)
        if not isfinite(norm) or norm <= 0:
            raise EncoderError("invalid_vector")
        return tuple(v / norm for v in total)


def probe():
    """The worker verifies the model and computes a Chinese vector before returning its version."""
    with Encoder() as encoder:
        return encoder.version
