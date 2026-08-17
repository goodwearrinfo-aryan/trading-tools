"""Sentiment filter — optional soft gate on signals.

Backends:
  - KeywordBackend: simple bag-of-words, no API key needed (default).
  - (future) LLMBackend: Claude/GPT scoring. Not implemented yet.

The wrapper `SentimentFilter` enforces the enabled/disabled toggle so
the live loop can read `SENTIMENT_ENABLED` from settings without
conditioning the call site.

Returns a float in [-1, +1]:
  +1 = strongly bullish
   0 = neutral
  -1 = strongly bearish
"""
from __future__ import annotations

import re
from typing import Protocol


class SentimentBackend(Protocol):
    def score(self, headlines: list[str]) -> float: ...


_POS_WORDS = {
    "rally", "rallies", "surge", "surges", "moon", "moonshot", "breakout",
    "bullish", "bull", "adoption", "accumulate", "accumulation",
    "approval", "approved", "etf", "halving", "partnership", "milestone",
    "growth", "gain", "gains", "rising", "uptrend", "ath", "all-time high",
    "inflows", "buy", "buys", "buying", "support", "strong",
}

_NEG_WORDS = {
    "crash", "dump", "dumping", "hack", "hacked", "exploit", "exploited",
    "fraud", "scam", "rugpull", "rug", "liquidation", "liquidations",
    "bearish", "bear", "sell", "selling", "sells", "collapse", "collapsed",
    "ban", "banned", "regulation", "sec", "lawsuit", "investigation",
    "outflow", "outflows", "weak", "fear", "panic", "plunge", "plunges",
    "downtrend", "loss", "losses", "drop", "drops", "dropping",
}

_WORD_RE = re.compile(r"\b[a-zA-Z][a-zA-Z\-']+\b")


class KeywordBackend:
    """Pure-Python keyword bag-of-words sentiment. No external calls."""

    def __init__(self, pos_words: set[str] | None = None, neg_words: set[str] | None = None) -> None:
        self.pos = pos_words or _POS_WORDS
        self.neg = neg_words or _NEG_WORDS

    def score(self, headlines: list[str]) -> float:
        if not headlines:
            return 0.0
        pos_count = 0
        neg_count = 0
        total_words = 0
        for text in headlines:
            words = [w.lower() for w in _WORD_RE.findall(text)]
            total_words += len(words)
            pos_count += sum(1 for w in words if w in self.pos)
            neg_count += sum(1 for w in words if w in self.neg)
        if total_words == 0:
            return 0.0
        net = (pos_count - neg_count) / max(total_words, 1)
        # Clamp to [-1, +1]
        return max(-1.0, min(1.0, net * 10.0))  # scale up since single words are sparse


class SentimentFilter:
    """Wrapper that gates scoring on an enabled flag."""

    def __init__(self, backend: SentimentBackend, *, enabled: bool = False) -> None:
        self.backend = backend
        self.enabled = enabled

    def score(self, pair: str, headlines: list[str]) -> float:
        if not self.enabled:
            return 0.0
        return self.backend.score(headlines)