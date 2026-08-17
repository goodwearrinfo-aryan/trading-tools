"""Candle buffer tests.

Rolling per-pair OHLCV buffer. Strategy reads from here to compute indicators.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.data.buffer import CandleBuffer
from src.exchange.adapter import Candle


def _candle(seconds_ago: int, close: float = 100.0) -> Candle:
    ts = datetime(2026, 6, 22, 12, 0, 0, tzinfo=timezone.utc) - timedelta(seconds=seconds_ago)
    return Candle(
        timestamp=ts,
        open=close - 0.5,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=10.0,
    )


def test_empty_buffer_has_no_candles():
    buf = CandleBuffer(max_size=100)
    assert len(buf) == 0
    assert buf.latest(10) == []


def test_update_appends_candle():
    buf = CandleBuffer(max_size=10)
    buf.update(_candle(0))
    assert len(buf) == 1


def test_update_replaces_existing_candle_same_timestamp():
    buf = CandleBuffer(max_size=10)
    c1 = _candle(0, close=100.0)
    c2 = _candle(0, close=101.0)  # same timestamp, different close (live candle update)
    buf.update(c1)
    buf.update(c2)
    assert len(buf) == 1
    assert buf.latest(1)[0].close == 101.0


def test_buffer_respects_max_size():
    buf = CandleBuffer(max_size=5)
    for i in range(10):
        buf.update(_candle(i * 900, close=100 + i))  # 15-min apart
    assert len(buf) == 5
    # The OLDEST 5 should have been dropped
    closes = [c.close for c in buf.latest(10)]
    assert closes == [105, 106, 107, 108, 109]


def test_latest_returns_n_most_recent():
    buf = CandleBuffer(max_size=100)
    for i in range(20):
        buf.update(_candle(i * 900, close=100 + i))
    last_3 = buf.latest(3)
    assert len(last_3) == 3
    assert [c.close for c in last_3] == [117, 118, 119]


def test_latest_clamps_to_buffer_size():
    buf = CandleBuffer(max_size=100)
    for i in range(3):
        buf.update(_candle(i * 900, close=100 + i))
    assert len(buf.latest(50)) == 3


def test_last_closed_excludes_current_candle():
    """The most recent candle is always considered still-forming (default-safe).

    Indicators must compute on closed candles only. last_closed() excludes the
    latest candle to enforce this. Use mark-and-update (see next test) only
    if you want a different policy.
    """
    buf = CandleBuffer(max_size=10)
    for i in range(5):
        buf.update(_candle(i * 900, close=100 + i))
    closed = buf.last_closed()
    assert len(closed) == 4  # 5 stored, latest is treated as forming
    assert closed[-1].close == 103


def test_mark_current_candle_excludes_it_from_last_closed():
    buf = CandleBuffer(max_size=10)
    for i in range(5):
        buf.update(_candle(i * 900, close=100 + i))
    # Update the latest one again to mark it "current/forming"
    latest = buf.latest(1)[0]
    buf.update(Candle(
        timestamp=latest.timestamp,
        open=latest.open, high=latest.high, low=latest.low,
        close=105.5, volume=12.0,  # live price tick
    ))
    closed = buf.last_closed()
    assert len(closed) == 4
    assert closed[-1].close == 103  # the 4th-most-recent


def test_closes_returns_just_close_prices():
    buf = CandleBuffer(max_size=10)
    for i in range(5):
        buf.update(_candle(i * 900, close=200 + i))
    assert buf.closes() == [200, 201, 202, 203, 204]


def test_buffer_per_pair_isolation():
    """Two pairs should not contaminate each other."""
    buf = CandleBuffer(max_size=10)
    buf.update(_candle(0, close=100), pair="BTC/USDT")
    buf.update(_candle(0, close=3000), pair="ETH/USDT")
    assert buf.latest(1, pair="BTC/USDT")[0].close == 100
    assert buf.latest(1, pair="ETH/USDT")[0].close == 3000


def test_unknown_pair_returns_empty():
    buf = CandleBuffer(max_size=10)
    assert buf.latest(10, pair="DOGE/USDT") == []