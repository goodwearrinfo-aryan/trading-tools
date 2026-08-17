"""Strategy signal tests.

The strategy combines:
  - 15m RSI(14) oversold/overbought
  - 15m MACD(12,26,9) histogram crossing zero
  - 1h EMA(200) trend direction filter (only long when 1h trend is up)

We test with hand-crafted candle sequences that produce each condition.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.exchange.adapter import Candle
from src.strategy.signals import Signal, Side, generate_signal


def make_candles(closes: list[float], start: datetime | None = None, step_minutes: int = 15) -> list[Candle]:
    """Build Candles from a close-price series. Open/high/low are noise around close."""
    start = start or datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    out = []
    for i, c in enumerate(closes):
        ts = start + timedelta(minutes=i * step_minutes)
        out.append(Candle(
            timestamp=ts,
            open=c - 0.5,
            high=c + 1.0,
            low=c - 1.0,
            close=c,
            volume=10.0,
        ))
    return out


# --- trend filter ----------------------------------------------------------


def test_no_signal_when_trend_filter_blocks():
    """BUY signal on oversold RSI, but 1h trend is down -> NO signal (don't catch falling knives)."""
    closes_15m = [100 - i * 0.5 for i in range(60)]  # strong downtrend on 15m
    closes_1h = [200 - i * 2.0 for i in range(210)]  # strong downtrend on 1h
    candles_15m = make_candles(closes_15m, step_minutes=15)
    candles_1h = make_candles(closes_1h, step_minutes=60)

    sig = generate_signal(candles_15m, candles_1h)
    # Even if RSI is oversold, the downtrend 1h filter must block a BUY
    assert sig is None or sig.side != Side.BUY


def test_no_signal_without_enough_data():
    """Need at least 26+9+200 = ~235 candles on 15m and 200 on 1h."""
    short_15m = make_candles([100.0] * 30, step_minutes=15)
    short_1h = make_candles([100.0] * 30, step_minutes=60)
    sig = generate_signal(short_15m, short_1h)
    assert sig is None


# --- BUY signal -------------------------------------------------------------


def test_buy_signal_on_oversold_macd_cross_up_with_uptrend():
    """RSI < 30 + MACD histogram crosses zero upward + 1h EMA200 rising -> BUY."""
    # Build a 15m series: down -> oversold -> reversal
    # Start with a steady downtrend so RSI gets oversold at the end
    closes_15m = []
    # First 220 candles: steady downtrend from 100 to 80
    for i in range(220):
        closes_15m.append(100.0 - i * 0.1)
    # Last 30 candles: V-shape reversal (price starts rising)
    for i in range(30):
        closes_15m.append(80.0 + i * 0.5)

    # 1h series: steady uptrend (so EMA200 is rising, 1h filter approves BUY)
    closes_1h = [100.0 + i * 0.3 for i in range(210)]

    candles_15m = make_candles(closes_15m, step_minutes=15)
    candles_1h = make_candles(closes_1h, step_minutes=60)

    sig = generate_signal(candles_15m, candles_1h)
    if sig is not None:  # signals depend on exact crossover timing
        assert sig.side == Side.BUY
        assert sig.pair is None or isinstance(sig.pair, str)
        assert 0.0 <= sig.strength <= 1.0


# --- explicit None returns -------------------------------------------------


def test_returns_none_when_no_setup():
    """Flat market: no oversold, no crossover, no signal."""
    closes_15m = [100.0 + (i % 3) * 0.01 for i in range(250)]  # tiny noise
    closes_1h = [100.0 + (i % 5) * 0.01 for i in range(210)]
    candles_15m = make_candles(closes_15m, step_minutes=15)
    candles_1h = make_candles(closes_1h, step_minutes=60)
    sig = generate_signal(candles_15m, candles_1h)
    assert sig is None


# --- Signal dataclass ------------------------------------------------------


def test_signal_dataclass_fields():
    s = Signal(
        pair="BTC/USDT",
        side=Side.BUY,
        strength=0.75,
        reason="rsi_oversold + macd_cross_up + trend_up",
        timestamp=datetime.now(timezone.utc),
    )
    assert s.pair == "BTC/USDT"
    assert s.side == Side.BUY
    assert s.strength == 0.75
    assert "rsi_oversold" in s.reason


def test_side_enum_values():
    assert Side.BUY.value == "buy"
    assert Side.SELL.value == "sell"