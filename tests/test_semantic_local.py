"""Run actual local BGE sessions under the project offline runner, on invented text only."""

from math import hypot, isclose, sumprod

import pytest

from novel.core.rights import RightsError
from novel.library.rank import Batches, Ranker, Score
from ops.encoder import EncoderError, SemanticEncoder, SemanticReranker, lexical
from tests.test_library_rank import Scores, item, recall

pytestmark = pytest.mark.offline


def test_case_C04_semantic_token_offsets_exact_norm_and_reuse():
    text = "纸鹤🐟过桥。ＡＢＣ\r\n" * 240 + "尾"
    with SemanticEncoder() as model:
        assert model.version != lexical.Encoder.version
        with SemanticEncoder() as other:
            assert other._engine is model._engine
            (count,) = other.count((text,))
        assert count > 1024 and count != len(text)
        chunks, empty = model.split((text, ""))
        assert not empty and len(chunks) > 1
        cursor = 0
        for start, end, tokens in chunks:
            assert cursor == start < end <= len(text)
            assert 0 < tokens <= 1024 and model.count((text[start:end],)) == (tokens,)
            cursor = end
        assert cursor == len(text)
        with pytest.raises(EncoderError, match="input_too_long"):
            model.encode((text,))
        with pytest.raises(EncoderError, match="empty_input"):
            model.encode(("　",))
        query, a, b = model.encode(("归还凭据", "他交回了字据。", "豆花出锅，街上还是黑的。"))
        assert len(query) == 1024 and all(
            isclose(hypot(*x), 1, abs_tol=1e-5) for x in (query, a, b)
        )
        assert sumprod(query, a) > sumprod(query, b)
        assert model.encode(("归还凭据",)) == (query,)
    with pytest.raises(EncoderError, match="encoder_closed"):
        model.count(("甲",))


def test_case_G06_semantic_tail_overlap_and_input_tokens():
    prefix = "他蘸着凉茶洗了一遍笔，檐下落着雨。" * 82
    tails = ("当铺伙计终于找回丢失的红色账簿。", "他又喝了两杯茶。")
    question = "典当行找到了失窃的账册"
    with SemanticReranker() as rank:
        assert rank.version != lexical.Reranker.version
        with pytest.raises(EncoderError, match="input_too_long"):
            rank.score("字" * 4096, (("", "原句"),))
        result = rank.score(question, tuple(("", prefix + t) for t in tails))
        assert result.version == rank.version and result.items[0].logit > result.items[1].logit
        for score, tail in zip(result.items, tails, strict=True):
            assert score.description_end == 0 and score.quote_end == len(prefix + tail)
            assert len(score.windows) > 1 and score.tokens == sum(n for _, _, n in score.windows)
            covered = 0
            for a, b, n in score.windows:
                assert (
                    a == 0 if not covered else 0 < a < covered
                ) and covered < b <= score.quote_end
                assert 0 < n <= 1024
                covered = b
            assert covered == score.quote_end
        # Repeated 资料 is a single token. A long string may still fit without cropping.
        fits, short = rank.score(
            question, (("资料" * 120, tails[0]), ("资料" * 1800, tails[0]))
        ).items
        assert fits.description_end == 240 and fits.tokens <= 1024
        assert 0 < short.description_end <= 192 and short.quote_end == len(tails[0])
        assert short.windows == ((0, len(tails[0]), short.tokens),)


def test_case_G06_window_gap_token_drift_and_overflow():
    ask = recall(keyword=[item(1)])
    scorer = Scores()
    for windows in (
        ((0, 2, 10), (3, 4, 10)),
        ((0, 3, 10),),
        ((0, 4, 19),),
        ((0, 4, 1025),),
        ((0, 4),),
    ):
        bad = Score(0.8, 1025 if windows == ((0, 4, 1025),) else 20, 0, 4, windows)
        scorer.score = lambda *args, row=bad: Batches("7" * 64, (row,))
        with pytest.raises(RightsError, match="invalid_score_window"):
            Ranker(scorer, verify=lambda _: True).rank(ask)
    good = Score(0.8, 20, 0, 4, ((0, 3, 10), (2, 4, 10)))
    scorer.score = lambda *args: Batches("7" * 64, (good,))
    assert Ranker(scorer, verify=lambda _: True).rank(ask).audit[0].score == good


def test_case_C04_semantic_pooling_has_distinct_version_and_keeps_tail():
    from ops.encoder import Encoder

    with Encoder() as worker, SemanticEncoder() as strict:
        assert worker.version != strict.version
        text = "春" * 550 + "秋" * 550
        (spans,) = worker.split((text,))
        assert len(spans) == 2
        (got,) = worker.encode((text,))
        left, right = strict.encode(tuple(text[a:b] for a, b, _ in spans))
        assert isclose(hypot(*got), 1) and sumprod(got, right) > sumprod(left, right)
