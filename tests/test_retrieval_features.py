"""Actual local Chinese features. No reader, model weights, network, or external text."""

from math import isclose, sumprod

import pytest

from ops.encoder.lexical import Encoder, EncoderError, Reranker, probe

pytestmark = pytest.mark.offline


def test_case_C04_vector_repeatability_order_and_lexical_bridge():
    with Encoder() as local:
        rows = ("归还凭据", "他交回了字据。", "豆花出锅，街上还是黑的。", "。")
        query, found, unrelated, punctuation = local.encode(rows)
        assert sumprod(query, found) > sumprod(query, unrelated)
        assert len(punctuation) == 1024
        assert all(isclose(sumprod(v, v), 1) for v in local.encode(rows))
        assert local.encode(rows[::-1]) == (punctuation, unrelated, found, query)
        assert local.version == probe() and len(local.version) == 64


def test_case_C04_offsets_and_no_truncation():
    text = "ＡＢＣ𠀀" * 2048
    with Encoder() as local:
        assert local.count([text]) == (8192,)
        assert len(local.encode([text])[0]) == 1024
        with pytest.raises(EncoderError, match="input_too_long"):
            local.encode([text + "尾"])
        with pytest.raises(EncoderError, match="empty_input"):
            local.encode(["　"])
        with pytest.raises(EncoderError, match="invalid_batch"):
            local.encode("abc")
        raw = text * 2 + "尾"
        (parts,) = local.split([raw])
        assert len(parts) == 3 and "".join(raw[a:b] for a, b, _ in parts) == raw
        assert all(0 < n == b - a <= 8192 for a, b, n in parts)


def test_case_G06_local_pair_boundary_and_question_isolation():
    with Reranker() as local:
        key = "归还信物"
        # The unseen suffix must not affect the ranking.
        prefix = "白" * (1024 - len(key) - 1)
        a, b = local.score(key, (("", prefix + key), ("", prefix + "藏起佩剑"))).items
        assert a == b and a.tokens == 1024 and a.quote_end == len(prefix)
        left, right = local.score(key, (("", "归还信物。"), ("", "倒茶。"))).items
        assert left.logit > right.logit
        assert local.version != probe()
        with pytest.raises(EncoderError, match="empty_pair"):
            local.score(key, (("描述", "　"),))
        with pytest.raises(EncoderError, match="input_too_long"):
            local.score("字" * 1023, (("", "凭证"),))
