"""Exchange adapter tests.

We inject a fake ccxt client so tests don't touch the network.
The adapter wraps ccxt with a normalized async interface.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest

from src.exchange.adapter import (
    ExchangeAdapter,
    OrderResult,
    OrderSide,
    OrderType,
    Ticker,
)


class FakeCCXTClient:
    """Drop-in fake for ccxt's binance() client. Async methods only."""

    def __init__(self) -> None:
        self.fetch_ticker = AsyncMock(
            return_value={
                "symbol": "BTC/USDT",
                "last": 67000.50,
                "bid": 66999.0,
                "ask": 67001.0,
                "timestamp": 1719000000000,
                "baseVolume": 1234.56,
                "info": {},
            }
        )
        self.fetch_ohlcv = AsyncMock(
            return_value=[
                [1718996400000, 66800.0, 67100.0, 66700.0, 67050.0, 100.5],
                [1718997300000, 67050.0, 67200.0, 67000.0, 67150.0, 110.2],
                [1718998200000, 67150.0, 67250.0, 67100.0, 67200.0, 95.8],
            ]
        )
        self.fetch_balance = AsyncMock(
            return_value={
                "free": {"USDT": 10000.0, "BTC": 0.1},
                "used": {"USDT": 0.0, "BTC": 0.0},
                "total": {"USDT": 10000.0, "BTC": 0.1},
                "info": {},
            }
        )
        self.create_order = AsyncMock(
            return_value={
                "id": "order-123",
                "symbol": "BTC/USDT",
                "type": "market",
                "side": "buy",
                "amount": 0.01,
                "price": 67000.0,
                "filled": 0.01,
                "remaining": 0.0,
                "status": "closed",
                "timestamp": 1719000000000,
                "fee": {"cost": 0.067, "currency": "USDT"},
                "info": {},
            }
        )


@pytest.fixture
def fake_client() -> FakeCCXTClient:
    return FakeCCXTClient()


@pytest.fixture
def adapter(fake_client: FakeCCXTClient) -> ExchangeAdapter:
    return ExchangeAdapter(client=fake_client)


# --- fetch_ticker ----------------------------------------------------------


async def test_fetch_ticker_returns_normalized_dict(adapter: ExchangeAdapter):
    ticker = await adapter.fetch_ticker("BTC/USDT")
    assert isinstance(ticker, Ticker)
    assert ticker.symbol == "BTC/USDT"
    assert ticker.last == 67000.50
    assert ticker.bid == 66999.0
    assert ticker.ask == 67001.0
    assert ticker.timestamp == datetime.fromtimestamp(1719000000, tz=timezone.utc)
    assert ticker.spread == pytest.approx(2.0)  # ask - bid


async def test_fetch_ticker_propagates_errors(adapter: ExchangeAdapter, fake_client: FakeCCXTClient):
    fake_client.fetch_ticker.side_effect = ConnectionError("binance down")
    with pytest.raises(ConnectionError):
        await adapter.fetch_ticker("BTC/USDT")


# --- fetch_ohlcv ------------------------------------------------------------


async def test_fetch_ohlcv_returns_list_of_candles(adapter: ExchangeAdapter):
    candles = await adapter.fetch_ohlcv("BTC/USDT", "15m", limit=3)
    assert len(candles) == 3
    first = candles[0]
    # (timestamp, open, high, low, close, volume)
    assert first.timestamp == datetime.fromtimestamp(1718996400, tz=timezone.utc)
    assert first.open == 66800.0
    assert first.high == 67100.0
    assert first.low == 66700.0
    assert first.close == 67050.0
    assert first.volume == 100.5


async def test_fetch_ohlcv_forwards_limit_and_timeframe(adapter: ExchangeAdapter, fake_client: FakeCCXTClient):
    await adapter.fetch_ohlcv("ETH/USDT", "1h", limit=200)
    fake_client.fetch_ohlcv.assert_awaited_once_with("ETH/USDT", "1h", limit=200)


# --- fetch_balance ---------------------------------------------------------


async def test_fetch_balance_returns_normalized(adapter: ExchangeAdapter):
    bal = await adapter.fetch_balance()
    assert bal["free"]["USDT"] == 10000.0
    assert bal["total"]["BTC"] == 0.1


# --- create_order ---------------------------------------------------------


async def test_create_order_returns_order_result(adapter: ExchangeAdapter):
    result = await adapter.create_order(
        pair="BTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        amount=0.01,
    )
    assert isinstance(result, OrderResult)
    assert result.id == "order-123"
    assert result.symbol == "BTC/USDT"
    assert result.side == "buy"
    assert result.amount == 0.01
    assert result.price == 67000.0
    assert result.status == "closed"


async def test_create_order_passes_args_to_ccxt(adapter: ExchangeAdapter, fake_client: FakeCCXTClient):
    await adapter.create_order(
        pair="ETH/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        amount=1.5,
        price=3500.0,
    )
    # ccxt signature: create_order(symbol, type, side, amount, price, params)
    fake_client.create_order.assert_awaited_once_with(
        "ETH/USDT", "limit", "sell", 1.5, 3500.0
    )


# --- misc -------------------------------------------------------------------


def test_order_side_and_type_enums():
    assert OrderSide.BUY.value == "buy"
    assert OrderSide.SELL.value == "sell"
    assert OrderType.MARKET.value == "market"
    assert OrderType.LIMIT.value == "limit"