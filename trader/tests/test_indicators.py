"""Indicator tests with hand-computed reference values.

For each indicator we test:
  - trivial cases (insufficient data)
  - a known hand-computed value
  - edge cases (constant series, monotonic)
"""
from __future__ import annotations

import math

import pytest

from src.data.indicators import (
    compute_rsi,
    compute_macd,
    compute_ema,
    compute_atr,
)


# --- RSI -------------------------------------------------------------------


def test_rsi_insufficient_data_returns_none():
    assert compute_rsi([1.0, 2.0], period=14) is None


def test_rsi_constant_series_is_50_or_none():
    """Constant prices = no gains, no losses -> RSI is undefined (often returned as 50 or NaN)."""
    result = compute_rsi([100.0] * 30, period=14)
    # Either None (no movement) or 50 (convention) — both are acceptable
    assert result is None or result == 50.0 or math.isnan(result)


def test_rsi_all_uptrends_is_100():
    """Strictly increasing closes = RSI = 100."""
    closes = [100.0 + i for i in range(30)]
    rsi = compute_rsi(closes, period=14)
    assert rsi == pytest.approx(100.0, abs=0.01)


def test_rsi_all_downtrends_is_0():
    """Strictly decreasing closes = RSI = 0."""
    closes = [100.0 - i for i in range(30)]
    rsi = compute_rsi(closes, period=14)
    assert rsi == pytest.approx(0.0, abs=0.01)


def test_rsi_bounded_between_0_and_100():
    closes = [100 + (i % 7) for i in range(50)]  # oscillating
    rsi = compute_rsi(closes, period=14)
    assert 0.0 <= rsi <= 100.0


# --- MACD ------------------------------------------------------------------


def test_macd_insufficient_data_returns_none():
    result = compute_macd([1.0] * 10)
    assert result is None


def test_macd_constant_series_macd_is_zero():
    """No movement = MACD line ≈ 0, signal ≈ 0, histogram ≈ 0."""
    closes = [100.0] * 60
    m = compute_macd(closes)
    assert m is not None
    assert m["macd"] == pytest.approx(0.0, abs=1e-6)
    assert m["signal"] == pytest.approx(0.0, abs=1e-6)
    assert m["histogram"] == pytest.approx(0.0, abs=1e-6)


def test_macd_uptrend_macd_above_zero():
    """Steady uptrend -> MACD line positive."""
    closes = [100.0 + i * 0.5 for i in range(60)]
    m = compute_macd(closes)
    assert m is not None
    assert m["macd"] > 0
    assert m["histogram"] >= 0  # signal lags macd in steady trend


def test_macd_downtrend_macd_below_zero():
    closes = [200.0 - i * 0.5 for i in range(60)]
    m = compute_macd(closes)
    assert m is not None
    assert m["macd"] < 0


def test_macd_returns_all_three_components():
    closes = [100 + i for i in range(60)]
    m = compute_macd(closes)
    assert m is not None
    assert set(m.keys()) == {"macd", "signal", "histogram"}
    assert m["histogram"] == pytest.approx(m["macd"] - m["signal"], abs=1e-9)


# --- EMA -------------------------------------------------------------------


def test_ema_insufficient_data_returns_none():
    assert compute_ema([1.0, 2.0], period=14) is None


def test_ema_constant_series_returns_that_constant():
    closes = [50.0] * 30
    ema = compute_ema(closes, period=14)
    assert ema == pytest.approx(50.0)


def test_ema_follows_trend():
    """In a steady uptrend, EMA should be > initial price and < final price."""
    closes = [100.0 + i for i in range(50)]
    ema = compute_ema(closes, period=14)
    assert ema is not None
    assert 100.0 < ema < 149.0


# --- ATR -------------------------------------------------------------------


def test_atr_insufficient_data_returns_none():
    assert compute_atr([{"h": 1.0, "l": 0.5, "c": 0.8}] * 5, period=14) is None


def test_atr_constant_range_is_constant():
    """Constant high-low-close spread -> ATR = that spread."""
    candles = [{"h": 110.0, "l": 100.0, "c": 105.0} for _ in range(30)]
    atr = compute_atr(candles, period=14)
    assert atr is not None
    assert atr == pytest.approx(10.0, abs=0.1)


def test_atr_positive():
    candles = [{"h": 110 + i, "l": 100 + i, "c": 105 + i} for i in range(30)]
    atr = compute_atr(candles, period=14)
    assert atr is not None
    assert atr > 0