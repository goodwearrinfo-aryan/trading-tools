"""Sentiment filter tests — keyword-based, no LLM needed for v1.

Returns a score in [-1, +1]. Positive = bullish, negative = bearish.
The strategy can multiply signal strength by this score as a soft filter
(disable when sentiment is strongly contrary to the signal direction).
"""
from __future__ import annotations

import pytest

from src.sentiment.filter import KeywordBackend, SentimentFilter


# --- KeywordBackend -------------------------------------------------------


def test_positive_words_score_positive():
    backend = KeywordBackend()
    score = backend.score(["Bitcoin rallies to new all-time high on strong ETF inflows"])
    assert score > 0


def test_negative_words_score_negative():
    backend = KeywordBackend()
    score = backend.score(["Crypto crash as exchange hack triggers mass liquidation"])
    assert score < 0


def test_neutral_text_scores_near_zero():
    backend = KeywordBackend()
    score = backend.score(["Bitcoin price today is reported on CoinMarketCap."])
    assert -0.2 <= score <= 0.2


def test_empty_headlines_returns_zero():
    backend = KeywordBackend()
    assert backend.score([]) == 0.0


def test_score_bounded_in_minus1_plus1():
    backend = KeywordBackend()
    score = backend.score(["rally breakout moon adoption halving bullish surge"])
    assert -1.0 <= score <= 1.0


def test_mixed_signals_cant_exceed_extremes():
    """Positive-only and negative-only texts should give the most extreme scores."""
    backend = KeywordBackend()
    pos = backend.score(["massive rally breakout moon"])
    neg = backend.score(["crash hack exploit fraud dump"])
    mixed = backend.score(["rally breakout moon crash hack exploit fraud dump"])
    # Mixed magnitude should be less than or equal to either extreme.
    assert abs(mixed) <= abs(pos) + 1e-9
    assert abs(mixed) <= abs(neg) + 1e-9
    # And mixed should be non-positive (more neg words than pos in this fixture).
    assert mixed <= 0 + 1e-9


# --- SentimentFilter wrapper ----------------------------------------------


def test_filter_default_is_disabled():
    f = SentimentFilter(backend=KeywordBackend(), enabled=False)
    score = f.score("BTC/USDT", ["anything"])
    assert score == 0.0


def test_filter_enabled_uses_backend():
    backend = KeywordBackend()
    f = SentimentFilter(backend=backend, enabled=True)
    score = f.score("BTC/USDT", ["rally breakout"])
    assert score > 0


def test_filter_handles_no_headlines():
    f = SentimentFilter(backend=KeywordBackend(), enabled=True)
    assert f.score("BTC/USDT", []) == 0.0