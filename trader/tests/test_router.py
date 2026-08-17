"""Order router tests.

Critical: paper mode must fill at LIVE bid/ask + simulated slippage,
NOT at mid. This is the polymarket "small edges die on the spread" lesson
carried into the crypto trader (see Decision Log 2026-06-22).

  BUY  fills at ask + extra_slippage (you pay the spread + then some)
  SELL fills at bid - extra_slippage (you receive less)

Live mode calls the exchange adapter directly with market orders.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from src.exchange.adapter import (
    ExchangeAdapter,
    OrderResult,
    OrderSide,
    OrderType,
    Ticker,
)
from src.execution.router import Fill, OrderRouter, RouterMode


@pytest.fixture
def fake_adapter() -> ExchangeAdapter:
    a = ExchangeAdapter.__new__(ExchangeAdapter)
    a._client = AsyncMock()
    a._client.fetch_ticker = AsyncMock(return_value={
        "symbol": "BTC/USDT",
        "last": 50000.0,
        "bid": 49999.0,
        "ask": 50001.0,
        "timestamp": 1719000000000,
        "baseVolume": 100.0,
        "info": {},
    })
    a._client.create_order = AsyncMock(return_value={
        "id": "live-1",
        "symbol": "BTC/USDT",
        "type": "market",
        "side": "buy",
        "amount": 0.01,
        "price": 50001.5,
        "filled": 0.01,
        "remaining": 0.0,
        "status": "closed",
        "timestamp": 1719000000000,
        "fee": {"cost": 0.05, "currency": "USDT"},
        "info": {},
    })
    return a


# --- PAPER mode ------------------------------------------------------------


async def test_paper_buy_fills_at_ask_plus_slippage(fake_adapter: ExchangeAdapter):
    router = OrderRouter(
        adapter=fake_adapter,
        mode=RouterMode.PAPER,
        slippage_pct=0.001,  # 10 bps extra slippage on top of spread
    )
    fill = await router.submit(pair="BTC/USDT", side="buy", qty=0.01)
    # bid=49999, ask=50001, spread = 2.0 (4 bps).
    # BUY: fill at ask + slippage. ask=50001, 0.1% slippage = 50.001 -> ~50051
    assert fill.pair == "BTC/USDT"
    assert fill.side == "buy"
    assert fill.qty == 0.01
    # Fill price = ask * (1 + slippage) = 50001 * 1.001 = 50051.001
    assert fill.price == pytest.approx(50001.0 * 1.001, abs=0.01)
    assert fill.fee > 0  # some fee simulated
    assert fill.mode == "paper"


async def test_paper_sell_fills_at_bid_minus_slippage(fake_adapter: ExchangeAdapter):
    router = OrderRouter(
        adapter=fake_adapter,
        mode=RouterMode.PAPER,
        slippage_pct=0.001,
    )
    fill = await router.submit(pair="BTC/USDT", side="sell", qty=0.01)
    # SELL: fill at bid - slippage. bid=49999, 0.1% slippage = 49.999 -> ~49949
    assert fill.side == "sell"
    assert fill.price == pytest.approx(49999.0 * (1 - 0.001), abs=0.01)


async def test_paper_fill_records_spread_cost(fake_adapter: ExchangeAdapter):
    """The whole point: paper P&L includes the spread. A mid-price fill would hide it."""
    router = OrderRouter(
        adapter=fake_adapter,
        mode=RouterMode.PAPER,
        slippage_pct=0.0,  # zero extra slippage, pure spread cost
    )
    buy = await router.submit("BTC/USDT", "buy", 0.01)
    sell = await router.submit("BTC/USDT", "sell", 0.01)
    # You bought at ask=50001, sold at bid=49999. Round-trip loss = 0.04/coin (the spread).
    # NOT zero. If it were zero, the router would be lying (mid-price fill).
    assert buy.price > sell.price
    round_trip_cost_per_unit = buy.price - sell.price
    assert round_trip_cost_per_unit == pytest.approx(2.0, abs=0.01)


# --- LIVE mode -------------------------------------------------------------


async def test_live_buy_calls_exchange_with_market_order(fake_adapter: ExchangeAdapter):
    router = OrderRouter(
        adapter=fake_adapter,
        mode=RouterMode.LIVE,
        slippage_pct=0.0,
    )
    fill = await router.submit(pair="BTC/USDT", side="buy", qty=0.01)
    assert fill.mode == "live"
    fake_adapter._client.create_order.assert_awaited_once()
    # The order should be a market buy
    args = fake_adapter._client.create_order.await_args
    assert args.args[0] == "BTC/USDT"
    assert args.args[1] == "market"
    assert args.args[2] == "buy"


async def test_live_sell_calls_exchange_with_market_order(fake_adapter: ExchangeAdapter):
    router = OrderRouter(adapter=fake_adapter, mode=RouterMode.LIVE, slippage_pct=0.0)
    await router.submit("BTC/USDT", "sell", 0.01)
    args = fake_adapter._client.create_order.await_args
    assert args.args[2] == "sell"


# --- input validation ------------------------------------------------------


async def test_rejects_unknown_mode():
    with pytest.raises(ValueError):
        OrderRouter(adapter=None, mode="weird", slippage_pct=0.0)  # type: ignore[arg-type]


async def test_rejects_zero_qty(fake_adapter: ExchangeAdapter):
    router = OrderRouter(fake_adapter, RouterMode.PAPER, slippage_pct=0.0)
    with pytest.raises(ValueError):
        await router.submit("BTC/USDT", "buy", 0.0)


async def test_rejects_negative_qty(fake_adapter: ExchangeAdapter):
    router = OrderRouter(fake_adapter, RouterMode.PAPER, slippage_pct=0.0)
    with pytest.raises(ValueError):
        await router.submit("BTC/USDT", "buy", -1.0)