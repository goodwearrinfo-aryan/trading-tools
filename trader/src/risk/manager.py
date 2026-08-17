"""Risk manager — gate every trade against drawdown, daily loss, position cap.

All sizing is in dollar terms. The smaller of (risk-based qty, position-cap qty)
wins, so a trade never risks more than `risk_per_trade` of equity AND never
concentrates more than `max_position_pct` of equity in a single position.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from src.strategy.signals import Signal


class RiskVerdict(str, Enum):
    ALLOW = "allow"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class PositionSize:
    qty: float             # base-currency units (e.g. BTC)
    notional: float        # quote-currency value (e.g. USDT)
    entry: float           # assumed fill price
    stop: float            # stop-loss price
    take_profit: float     # take-profit price
    risk_usd: float        # dollars at risk if stop hits


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: RiskVerdict
    reason: str
    sizing: PositionSize | None = None


class RiskManager:
    """Stateless risk gate. Pass current portfolio snapshot per call."""

    def __init__(
        self,
        *,
        risk_per_trade: float,
        max_position_pct: float,
        max_drawdown: float,
        daily_loss_limit: float,
        stop_atr_mult: float,
        take_profit_rr: float,
    ) -> None:
        self.risk_per_trade = risk_per_trade
        self.max_position_pct = max_position_pct
        self.max_drawdown = max_drawdown
        self.daily_loss_limit = daily_loss_limit
        self.stop_atr_mult = stop_atr_mult
        self.take_profit_rr = take_profit_rr

    def evaluate(
        self,
        signal: Signal,
        portfolio: object,           # duck-typed; tests pass a FakePortfolio
        *,
        entry_price: float,
        stop_distance: float,
    ) -> Decision:
        """Decide whether to take the trade, and at what size."""
        # 1. Drawdown guard
        if portfolio.drawdown >= self.max_drawdown:
            return Decision(
                RiskVerdict.REJECT,
                f"drawdown {portfolio.drawdown:.1%} >= max {self.max_drawdown:.1%}",
            )

        # 2. Daily loss guard
        if portfolio.daily_pnl_pct <= -self.daily_loss_limit:
            return Decision(
                RiskVerdict.REJECT,
                f"daily loss {portfolio.daily_pnl_pct:.1%} <= -{self.daily_loss_limit:.1%}",
            )

        # 3. Sanity on stop
        if stop_distance <= 0 or entry_price <= 0:
            return Decision(
                RiskVerdict.REJECT,
                f"invalid sizing inputs: entry={entry_price} stop_dist={stop_distance}",
            )

        equity: float = portfolio.equity
        risk_usd = equity * self.risk_per_trade

        # qty from risk: risk_usd / stop_distance
        qty_by_risk = risk_usd / stop_distance
        # qty from position cap: max_position_pct * equity / entry
        qty_by_cap = self.max_position_pct * equity / entry_price

        # Reject if we'd breach the position cap (existing position + new > max)
        new_position_pct = (qty_by_cap * entry_price) / equity  # = max_position_pct by construction
        if portfolio.position_pct + new_position_pct > self.max_position_pct * 1.01:
            # Tiny epsilon for float rounding
            return Decision(
                RiskVerdict.REJECT,
                f"existing position {portfolio.position_pct:.1%} + new "
                f"{new_position_pct:.1%} > cap {self.max_position_pct:.1%}",
            )

        qty = min(qty_by_risk, qty_by_cap)
        notional = qty * entry_price

        # Stop / take-profit
        if signal.side.value == "buy":
            stop = entry_price - stop_distance
            take_profit = entry_price + stop_distance * self.take_profit_rr
        else:
            stop = entry_price + stop_distance
            take_profit = entry_price - stop_distance * self.take_profit_rr

        sizing = PositionSize(
            qty=qty,
            notional=notional,
            entry=entry_price,
            stop=stop,
            take_profit=take_profit,
            risk_usd=risk_usd,
        )

        return Decision(RiskVerdict.ALLOW, "ok", sizing)