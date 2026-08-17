"""Risk manager tests.

The risk manager:
  - rejects when drawdown exceeds the limit
  - rejects when daily loss exceeds the daily limit
  - rejects when the new position would breach max_position_pct
  - sizes positions based on risk_per_trade * equity and stop distance
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from src.risk.manager import (
    Decision,
    PositionSize,
    RiskManager,
    RiskVerdict,
)
from src.strategy.signals import Side, Signal


@dataclass
class FakePortfolio:
    equity: float = 10000.0
    drawdown: float = 0.0
    daily_pnl_pct: float = 0.0
    position_pct: float = 0.0  # current position / equity


def make_signal(side: Side = Side.BUY, strength: float = 0.8) -> Signal:
    from datetime import datetime, timezone
    return Signal(
        pair="BTC/USDT",
        side=side,
        strength=strength,
        reason="test",
        timestamp=datetime.now(timezone.utc),
    )


@pytest.fixture
def risk() -> RiskManager:
    return RiskManager(
        risk_per_trade=0.01,        # 1% of equity at risk
        max_position_pct=0.25,      # max 25% of equity per position
        max_drawdown=0.10,          # halt at 10% drawdown
        daily_loss_limit=0.03,      # halt at 3% daily loss
        stop_atr_mult=2.0,
        take_profit_rr=2.0,
    )


# --- ALLOW path ------------------------------------------------------------


def test_allow_with_sized_position(risk: RiskManager):
    portfolio = FakePortfolio(equity=10000.0)
    signal = make_signal()
    decision = risk.evaluate(signal, portfolio, entry_price=100.0, stop_distance=2.0)
    # 1% of $10000 = $100 risk; stop $2 -> qty = 50; notional = 50*100 = $5000 = 50% of equity
    # BUT max_position_pct=25% caps it: qty = 0.25*10000/100 = 25; notional = $2500
    assert decision.verdict == RiskVerdict.ALLOW
    assert isinstance(decision.sizing, PositionSize)
    assert decision.sizing.qty == pytest.approx(25.0, abs=0.01)
    assert decision.sizing.notional == pytest.approx(2500.0, abs=0.01)
    assert decision.sizing.take_profit == pytest.approx(100.0 + 4.0)  # 2:1 R:R


def test_sizing_uses_smaller_of_risk_and_position_cap(risk: RiskManager):
    """If risk sizing exceeds position cap, position cap wins."""
    portfolio = FakePortfolio(equity=10000.0)
    # Tight stop = big qty from risk; position cap should override
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=0.5)
    # 1% of 10000 = $100 risk; stop $0.5 -> qty = 200 (risk sizing)
    # Cap at 25% of equity = $2500 / $100 = 25 qty
    assert decision.sizing.qty == pytest.approx(25.0, abs=0.01)


def test_sizing_with_wide_stop_yields_smaller_qty(risk: RiskManager):
    """Wide stop = small qty from risk, which is below the position cap."""
    portfolio = FakePortfolio(equity=10000.0)
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=20.0)
    # 1% of 10000 = $100; stop $20 -> qty = 5; well below cap
    assert decision.sizing.qty == pytest.approx(5.0, abs=0.01)


# --- REJECT paths ----------------------------------------------------------


def test_reject_when_drawdown_exceeds_limit(risk: RiskManager):
    portfolio = FakePortfolio(drawdown=0.12)  # > 10%
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=2.0)
    assert decision.verdict == RiskVerdict.REJECT
    assert "drawdown" in decision.reason.lower()


def test_reject_when_daily_loss_exceeds_limit(risk: RiskManager):
    portfolio = FakePortfolio(daily_pnl_pct=-0.05)  # 5% daily loss > 3% limit
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=2.0)
    assert decision.verdict == RiskVerdict.REJECT
    assert "daily" in decision.reason.lower() or "loss" in decision.reason.lower()


def test_reject_when_position_would_exceed_cap(risk: RiskManager):
    """Already 20% in this pair, new position would add 10% -> 30% > 25% cap."""
    portfolio = FakePortfolio(position_pct=0.20)
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=2.0)
    assert decision.verdict == RiskVerdict.REJECT
    assert "position" in decision.reason.lower() or "cap" in decision.reason.lower()


def test_reject_with_invalid_inputs(risk: RiskManager):
    """stop_distance=0 means no valid stop -> reject."""
    portfolio = FakePortfolio()
    decision = risk.evaluate(make_signal(), portfolio, entry_price=100.0, stop_distance=0.0)
    assert decision.verdict == RiskVerdict.REJECT


def test_sell_signal_risk_sizing(risk: RiskManager):
    """SELL signals size the same way as BUY (cap vs risk, whichever is smaller)."""
    portfolio = FakePortfolio(equity=10000.0)
    decision = risk.evaluate(make_signal(Side.SELL), portfolio, entry_price=2000.0, stop_distance=20.0)
    assert decision.verdict == RiskVerdict.ALLOW
    # risk: $100 / $20 = 5 qty; cap: 0.25*10000/2000 = 1.25 qty. Cap wins.
    assert decision.sizing.qty == pytest.approx(1.25, abs=0.01)
    # Take-profit below entry for shorts
    assert decision.sizing.take_profit == pytest.approx(2000.0 - 40.0)
    assert decision.sizing.stop == pytest.approx(2000.0 + 20.0)


# --- dataclass shape ------------------------------------------------------


def test_decision_dataclass_fields():
    d = Decision(verdict=RiskVerdict.ALLOW, reason="ok", sizing=None)
    assert d.verdict == RiskVerdict.ALLOW
    assert d.reason == "ok"
    assert d.sizing is None