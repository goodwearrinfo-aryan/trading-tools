"""Order router — paper or live fills with spread-aware pricing.

CRITICAL DESIGN RULE (2026-06-22 — from polymarket's "small edges die on
the spread" lesson):
  Paper fills MUST happen at live bid/ask + simulated slippage,
  NOT at mid. Otherwise the paper P&L lies and a strategy that only
  works on paper will lose money live.

  BUY  fills at: ask * (1 + slippage_pct)
  SELL fills at: bid * (1 - slippage_pct)

The spread itself is the minimum cost — even with zero extra slippage,
round-tripping a position through this router loses money equal to the
spread. That is honest.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from src.portfolio.state import Fill as PortfolioFill


class RouterMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


@dataclass(frozen=True, slots=True)
class Fill:
    """Normalized fill event from the router.

    This wraps PortfolioFill with the mode tag so the journal can record
    whether the fill was simulated or live.
    """
    pair: str
    side: str
    qty: float
    price: float
    fee: float
    ts: datetime
    mode: str            # 'paper' or 'live'
    slippage_pct: float  # slippage applied (paper only; live = 0)

    def to_portfolio_fill(self) -> PortfolioFill:
        return PortfolioFill(
            pair=self.pair,
            side=self.side,
            qty=self.qty,
            price=self.price,
            fee=self.fee,
            ts=self.ts,
        )


class _AdapterLike(Protocol):
    """What the router needs from an exchange adapter."""
    async def fetch_ticker(self, symbol: str): ...
    async def create_order(self, *, pair: str, side, order_type, amount: float, price: float | None = None): ...


class OrderRouter:
    """Routes orders. Paper mode fills locally with bid/ask + slippage;
    live mode calls the adapter."""

    def __init__(
        self,
        adapter: _AdapterLike | None,
        mode: RouterMode | str,
        *,
        slippage_pct: float = 0.0,
        fee_rate: float = 0.001,        # 10 bps default fee (Binance spot taker ~10bps)
    ) -> None:
        try:
            self.mode = RouterMode(mode)
        except ValueError as e:
            raise ValueError(f"unknown router mode: {mode!r}") from e
        self.adapter = adapter
        self.slippage_pct = max(0.0, float(slippage_pct))
        self.fee_rate = max(0.0, float(fee_rate))

    async def submit(self, pair: str, side: str, qty: float) -> Fill:
        if qty <= 0:
            raise ValueError(f"qty must be positive, got {qty}")
        side = side.lower()
        if side not in ("buy", "sell"):
            raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")

        if self.mode == RouterMode.LIVE:
            return await self._submit_live(pair, side, qty)
        return await self._submit_paper(pair, side, qty)

    async def _submit_paper(self, pair: str, side: str, qty: float) -> Fill:
        assert self.adapter is not None, "paper mode needs an adapter to fetch live ticker"
        ticker = await self.adapter.fetch_ticker(pair)
        bid = float(ticker.bid)
        ask = float(ticker.ask)

        if side == "buy":
            fill_price = ask * (1.0 + self.slippage_pct)
        else:
            fill_price = bid * (1.0 - self.slippage_pct)

        fee = fill_price * qty * self.fee_rate
        return Fill(
            pair=pair,
            side=side,
            qty=qty,
            price=fill_price,
            fee=fee,
            ts=datetime.now(timezone.utc),
            mode="paper",
            slippage_pct=self.slippage_pct,
        )

    async def _submit_live(self, pair: str, side: str, qty: float) -> Fill:
        assert self.adapter is not None, "live mode needs an adapter"
        # Local import to avoid circular
        from src.exchange.adapter import OrderSide as AOS, OrderType as AOT
        order_side = AOS.BUY if side == "buy" else AOS.SELL
        result = await self.adapter.create_order(
            pair=pair,
            side=order_side,
            order_type=AOT.MARKET,
            amount=qty,
        )
        price = result.price if result.price is not None else 0.0
        fee = result.fee_cost if result.fee_cost is not None else 0.0
        return Fill(
            pair=pair,
            side=side,
            qty=qty,
            price=price,
            fee=fee,
            ts=result.timestamp if isinstance(result.timestamp, datetime) else datetime.now(timezone.utc),
            mode="live",
            slippage_pct=0.0,
        )