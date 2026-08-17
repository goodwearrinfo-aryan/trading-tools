"""Tests for candle_export.py."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.data.buffer import CandleBuffer
from src.data.candle_export import (
    export_buffer,
    find_path,
    load_buffer,
)
from src.exchange.adapter import Candle


def _candle(seconds_ago: int, close: float = 100.0) -> Candle:
    ts = datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc) - __import__("datetime").timedelta(seconds=seconds_ago)
    return Candle(timestamp=ts, open=close - 0.5, high=close + 1.0, low=close - 1.0, close=close, volume=10.0)


def test_export_writes_json(tmp_path):
    buf = CandleBuffer(max_size=100)
    for i in range(50):
        buf.update(_candle(i * 900, close=100 + i), pair="BTC/USDT")
    path = export_buffer(buf, "BTC/USDT", "15m", tmp_path)
    assert path.exists()
    import json
    payload = json.loads(path.read_text())
    assert payload["pair"] == "BTC/USDT"
    assert payload["timeframe"] == "15m"
    assert payload["n"] == 50
    assert payload["candles"][0]["c"] == 100.0
    assert payload["candles"][-1]["c"] == 149.0


def test_export_respects_max_candles(tmp_path):
    buf = CandleBuffer(max_size=1000)
    for i in range(800):
        buf.update(_candle(i * 900, close=100 + i), pair="BTC/USDT")
    path = export_buffer(buf, "BTC/USDT", "15m", tmp_path, max_candles=100)
    import json
    payload = json.loads(path.read_text())
    assert payload["n"] == 100


def test_export_is_atomic_no_tmp_files_left(tmp_path):
    """After export, only the .json should exist, no .tmp leftover."""
    buf = CandleBuffer(max_size=10)
    buf.update(_candle(0, 100), pair="BTC/USDT")
    export_buffer(buf, "BTC/USDT", "15m", tmp_path)
    leftover = list(tmp_path.glob("*.tmp"))
    assert leftover == []


def test_filename_safe_for_special_chars():
    p = find_path("BTC/USDT", "15m")
    assert p.name == "candles_BTC_USDT_15m.json"


def test_load_returns_none_when_missing(tmp_path):
    result = load_buffer(tmp_path / "nope.json")
    assert result is None


def test_load_returns_candles_when_fresh(tmp_path):
    buf = CandleBuffer(max_size=10)
    buf.update(_candle(0, 100.0), pair="BTC/USDT")
    export_buffer(buf, "BTC/USDT", "15m", tmp_path)
    result = load_buffer(tmp_path / "candles_BTC_USDT_15m.json")
    assert result is not None
    assert len(result) == 1
    assert result[0]["c"] == 100.0


def test_load_returns_none_when_stale(tmp_path, monkeypatch):
    import os, time
    buf = CandleBuffer(max_size=10)
    buf.update(_candle(0, 100.0), pair="BTC/USDT")
    path = export_buffer(buf, "BTC/USDT", "15m", tmp_path)
    # Backdate the file mtime to 10 minutes ago
    old = time.time() - 600
    os.utime(path, (old, old))
    result = load_buffer(path, max_age_seconds=300)
    assert result is None