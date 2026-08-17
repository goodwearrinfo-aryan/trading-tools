"""Portfolio state tests.

Tracks cash, per-pair positions (long-only for v1), realized & unrealized P&L,
drawdown, daily P&L. Pure in-memory; the live loop mutates it as fills arrive.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.portfolio.state import (
    Fill,
    Portfolio,
    Position,
)


def test_initial_state_with_cash():
    p = Portfolio(initial_cash=10000.0)
    assert p.cash == 10000.0
    assert p.positions == {}
    assert p.equity(last_prices={}) == 10000.0


def test_buy_fill_opens_long_position():
    p = Portfolio(initial_cash=10000.0)
    p.apply_fill(Fill(
        pair="BTC/USDT", side="buy", qty=0.1, price=50000.0,
        fee=5.0, ts=datetime.now(timezone.utc),
    ))
    assert "BTC/USDT" in p.positions
    pos = p.positions["BTC/USDT"]
    assert pos.qty == pytest.approx(0.1)
    assert pos.avg_entry == pytest.approx(50000.0)
    assert p.cash == pytest.approx(10000.0 - 0.1 * 50000.0 - 5.0)  # 4995


def test_sell_fill_closes_position():
    p = Portfolio(initial_cash=10000.0)
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc)))
    p.apply_fill(Fill("BTC/USDT", "sell", 0.1, 55000.0, 5.5, datetime.now(timezone.utc)))
    # Realized P&L on sell: (55000 - 50000) * 0.1 - sell_fee 5.5 = 494.5
    # (the buy fee 5.0 was deducted from cash at buy time, not in realized_pnl)
    assert "BTC/USDT" not in p.positions
    assert p.realized_pnl_value() == pytest.approx(494.5)


def test_partial_sell_reduces_position():
    p = Portfolio(initial_cash=10000.0)
    p.apply_fill(Fill("BTC/USDT", "buy", 0.2, 50000.0, 10.0, datetime.now(timezone.utc)))
    p.apply_fill(Fill("BTC/USDT", "sell", 0.1, 55000.0, 5.5, datetime.now(timezone.utc)))
    pos = p.positions["BTC/USDT"]
    assert pos.qty == pytest.approx(0.1)
    assert pos.avg_entry == pytest.approx(50000.0)  # avg stays
    # Realized on sell: (55000-50000)*0.1 - sell_fee 5.5 = 494.5
    # (the buy fee 10.0 was deducted from cash at buy time, not realized_pnl)
    assert p.realized_pnl_value() == pytest.approx(494.5)


def test_buy_more_averages_up():
    p = Portfolio(initial_cash=100000.0)
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc)))
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 60000.0, 6.0, datetime.now(timezone.utc)))
    pos = p.positions["BTC/USDT"]
    assert pos.qty == pytest.approx(0.2)
    assert pos.avg_entry == pytest.approx(55000.0)  # (50000+60000)/2


def test_mark_to_market_includes_unrealized():
    p = Portfolio(initial_cash=10000.0)
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc)))
    # Cash = 10000 - 5000 - 5 = 4995
    # Position at 55000 -> 5500 notional; equity = 4995 + 5500 = 10495
    eq = p.equity({"BTC/USDT": 55000.0})
    assert eq == pytest.approx(10495.0)
    # Unrealized P&L = (55000-50000)*0.1 = 500
    assert p.unrealized_pnl({"BTC/USDT": 55000.0}) == pytest.approx(500.0)


def test_drawdown_tracks_peak_equity():
    p = Portfolio(initial_cash=10000.0)
    # No positions yet — equity is cash = 10000, peak = 10000, dd = 0
    assert p.drawdown({}) == 0.0
    # Open a position. Cost is 5000 + 5 fee. Equity = 4995. Peak stays 10000 -> dd = 5/10000 = 0.05%
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc)))
    assert p.drawdown({"BTC/USDT": 50000.0}) == pytest.approx(0.0005, abs=1e-4)
    # Price drops to 40000 -> equity = 4995 + 4000 = 8995; dd from peak = (10000-8995)/10000
    dd = p.drawdown({"BTC/USDT": 40000.0})
    assert dd == pytest.approx(0.1005, abs=1e-3)
    # Price recovers to 60000 -> equity = 4995 + 6000 = 10995; peak updated to 10995; dd = 0
    assert p.drawdown({"BTC/USDT": 60000.0}) == 0.0


def test_position_pct_helper():
    p = Portfolio(initial_cash=10000.0)
    p.apply_fill(Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc)))
    pct = p.position_pct("BTC/USDT", {"BTC/USDT": 50000.0})
    # Position value 5000 / equity 9995 ≈ 50%
    assert pct == pytest.approx(5000.0 / 9995.0, abs=1e-3)


def test_unknown_position_pct_is_zero():
    p = Portfolio(initial_cash=10000.0)
    assert p.position_pct("DOGE/USDT", {}) == 0.0


def test_fill_dataclass_fields():
    f = Fill("BTC/USDT", "buy", 0.1, 50000.0, 5.0, datetime.now(timezone.utc))
    assert f.pair == "BTC/USDT"
    assert f.side == "buy"
    assert f.qty == 0.1
    assert f.price == 50000.0
    assert f.fee == 5.0