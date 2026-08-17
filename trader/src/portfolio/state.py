"""Portfolio state — cash, positions, P&L, drawdown.

Long-only for v1. Every fill mutates state; mark-to-market is computed on
demand from a price snapshot.

The risk manager reads this state to make ALLOW/REJECT decisions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Fill:
    """A trade execution event."""
    pair: str
    side: str            # 'buy' or 'sell'
    qty: float
    price: float
    fee: float
    ts: datetime


@dataclass
class Position:
    pair: str
    qty: float = 0.0
    avg_entry: float = 0.0

    def market_value(self, price: float) -> float:
        return self.qty * price

    def unrealized_pnl(self, price: float) -> float:
        return (price - self.avg_entry) * self.qty


class Portfolio:
    """In-memory portfolio state. NOT thread-safe; mutate from one coroutine."""

    def __init__(self, initial_cash: float = 10_000.0) -> None:
        self.initial_cash = initial_cash
        self.cash = initial_cash
        self.positions: dict[str, Position] = {}
        self.realized_pnl_total = 0.0
        self._peak_equity = initial_cash

    def realized_pnl_value(self) -> float:
        return self.realized_pnl_total

    # --- fills -----------------------------------------------------------

    def apply_fill(self, fill: Fill) -> None:
        side = fill.side.lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"unknown side: {fill.side}")

        cost = fill.qty * fill.price
        pos = self.positions.get(fill.pair) or Position(fill.pair)

        if side == "buy":
            # New avg entry = (existing_qty * existing_avg + new_qty * new_price)
            #                 / total_qty
            new_qty = pos.qty + fill.qty
            if new_qty > 0:
                pos.avg_entry = (pos.qty * pos.avg_entry + fill.qty * fill.price) / new_qty
            pos.qty = new_qty
            self.cash -= cost + fill.fee
        else:  # sell
            if fill.qty > pos.qty:
                raise ValueError(f"sell qty {fill.qty} exceeds position {pos.qty} for {fill.pair}")
            # Realized P&L on the sold portion
            realized = (fill.price - pos.avg_entry) * fill.qty - fill.fee
            self.realized_pnl_total += realized
            pos.qty -= fill.qty
            self.cash += cost - fill.fee

        # Persist or clean up
        if pos.qty <= 1e-12:
            self.positions.pop(fill.pair, None)
        else:
            self.positions[fill.pair] = pos

    # --- mark to market --------------------------------------------------

    def equity(self, last_prices: dict[str, float]) -> float:
        eq = self.cash
        for pair, pos in self.positions.items():
            price = last_prices.get(pair, pos.avg_entry)
            eq += pos.market_value(price)
        # Track peak
        if eq > self._peak_equity:
            self._peak_equity = eq
        return eq

    def unrealized_pnl(self, last_prices: dict[str, float]) -> float:
        total = 0.0
        for pair, pos in self.positions.items():
            if pair in last_prices:
                total += pos.unrealized_pnl(last_prices[pair])
        return total

    def drawdown(self, last_prices: dict[str, float]) -> float:
        """Current drawdown as fraction from peak equity (0.0 = at peak)."""
        eq = self.equity(last_prices)
        if self._peak_equity <= 0:
            return 0.0
        return max(0.0, (self._peak_equity - eq) / self._peak_equity)

    def position_pct(self, pair: str, last_prices: dict[str, float]) -> float:
        """Current position value as fraction of equity."""
        pos = self.positions.get(pair)
        if pos is None or pos.qty == 0:
            return 0.0
        eq = self.equity(last_prices)
        if eq <= 0:
            return 0.0
        price = last_prices.get(pair, pos.avg_entry)
        return pos.market_value(price) / eq

    def realized_pnl(self) -> float:
        return self.realized_pnl_total