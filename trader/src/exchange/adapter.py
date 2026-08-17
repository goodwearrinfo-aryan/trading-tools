"""Exchange adapter — thin async wrapper around ccxt.

Normalizes ccxt's raw dict responses into typed dataclasses so the rest of
the bot doesn't import ccxt types directly. Tests inject a fake ccxt client.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol

import ccxt.async_support as ccxt  # used only in `from_settings`


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


@dataclass(frozen=True, slots=True)
class Ticker:
    symbol: str
    last: float
    bid: float
    ask: float
    timestamp: datetime
    base_volume: float | None = None

    @property
    def spread(self) -> float:
        """Absolute bid/ask spread. Most pairs on Binance have ~1-5 USDT spread on BTC."""
        return self.ask - self.bid


@dataclass(frozen=True, slots=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True, slots=True)
class OrderResult:
    id: str
    symbol: str
    side: str
    type: str
    amount: float
    price: float | None
    filled: float
    status: str
    timestamp: datetime
    fee_cost: float | None = None
    fee_currency: str | None = None


class _CCXTClient(Protocol):
    """Minimal subset of ccxt's async client we depend on."""

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]: ...
    async def fetch_ohlcv(self, symbol: str, timeframe: str, since: int | None = None, *, limit: int) -> list[list[float]]: ...
    async def fetch_balance(self) -> dict[str, Any]: ...
    async def create_order(self, symbol: str, type: str, side: str, amount: float, price: float | None = None, **params: Any) -> dict[str, Any]: ...


def _ms_to_dt(ms: int | None) -> datetime:
    if ms is None:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


class ExchangeAdapter:
    """Async, typed wrapper around a ccxt client.

    Production use:
        adapter = await ExchangeAdapter.from_settings(settings)
    Test use:
        adapter = ExchangeAdapter(client=FakeCCXTClient())
    """

    def __init__(self, client: _CCXTClient) -> None:
        self._client = client

    @classmethod
    def from_settings(cls, settings: Any, *, sandbox: bool | None = None) -> "ExchangeAdapter":
        """Build a live ccxt client from settings (Binance default).

        `sandbox` controls which venue OHLCV/ticker/order calls hit:
          - None (default): sandbox iff not settings.live_trading (safe default
            for the live trading loop — orders never touch mainnet unless
            LIVE_TRADING=1).
          - False: force mainnet, even with live_trading=False. Only safe for
            READ-ONLY use (e.g. backtesting historical candles) — mainnet has
            full history, testnet only retains a few weeks. Never pass
            sandbox=False for a client that will place orders unless
            live_trading is also true.
        """
        client_class = getattr(ccxt, settings.exchange)
        client = client_class({
            "apiKey": settings.binance_api_key,
            "secret": settings.binance_secret,
            "enableRateLimit": True,
            "options": {"defaultType": "spot"},
        })
        use_sandbox = (not settings.live_trading) if sandbox is None else sandbox
        if use_sandbox and hasattr(client, "set_sandbox_mode"):
            client.set_sandbox_mode(True)
        return cls(client)

    async def close(self) -> None:
        """Close the underlying ccxt client (releases HTTP connection pool)."""
        close = getattr(self._client, "close", None)
        if callable(close):
            result = close()
            if hasattr(result, "__await__"):
                await result

    # --- public API -------------------------------------------------------

    async def fetch_ticker(self, symbol: str) -> Ticker:
        raw = await self._client.fetch_ticker(symbol)
        return Ticker(
            symbol=raw["symbol"],
            last=float(raw["last"]),
            bid=float(raw["bid"]) if raw.get("bid") is not None else float(raw["last"]),
            ask=float(raw["ask"]) if raw.get("ask") is not None else float(raw["last"]),
            timestamp=_ms_to_dt(raw.get("timestamp")),
            base_volume=float(raw["baseVolume"]) if raw.get("baseVolume") is not None else None,
        )

    async def fetch_ohlcv(
        self, symbol: str, timeframe: str, since: int | None = None, *, limit: int
    ) -> list[Candle]:
        if since is None:
            raw = await self._client.fetch_ohlcv(symbol, timeframe, limit=limit)
        else:
            raw = await self._client.fetch_ohlcv(symbol, timeframe, since, limit=limit)
        out: list[Candle] = []
        for row in raw:
            # ccxt: [timestamp, open, high, low, close, volume]
            ts_ms, o, h, l, c, v = row[:6]
            out.append(Candle(
                timestamp=_ms_to_dt(int(ts_ms)),
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=float(v),
            ))
        return out

    async def fetch_ohlcv_range(
        self, symbol: str, timeframe: str, *, since_ms: int, until_ms: int, page_limit: int = 1000,
    ) -> list[Candle]:
        """Page through `fetch_ohlcv` to cover a wide time range (e.g. 90 days
        of 15m candles, which exceeds any single exchange page limit).

        Advances `since` by the last returned candle's timestamp + 1ms each
        page, stopping once we've reached `until_ms` or the exchange stops
        returning new candles (end of available history).
        """
        out: list[Candle] = []
        cursor = since_ms
        while cursor < until_ms:
            page = await self.fetch_ohlcv(symbol, timeframe, since=cursor, limit=page_limit)
            if not page:
                break
            out.extend(c for c in page if int(c.timestamp.timestamp() * 1000) < until_ms)
            last_ts_ms = int(page[-1].timestamp.timestamp() * 1000)
            if last_ts_ms <= cursor:
                break  # exchange isn't advancing; avoid an infinite loop
            cursor = last_ts_ms + 1
        return out

    async def fetch_balance(self) -> dict[str, dict[str, float]]:
        raw = await self._client.fetch_balance()
        free = {k: float(v) for k, v in (raw.get("free") or {}).items()}
        used = {k: float(v) for k, v in (raw.get("used") or {}).items()}
        total = {k: float(v) for k, v in (raw.get("total") or {}).items()}
        return {"free": free, "used": used, "total": total}

    async def create_order(
        self,
        *,
        pair: str,
        side: OrderSide,
        order_type: OrderType,
        amount: float,
        price: float | None = None,
        **params: Any,
    ) -> OrderResult:
        raw = await self._client.create_order(
            pair, order_type.value, side.value, amount, price, **params
        )
        # ccxt signature: create_order(symbol, type, side, amount, price, params)
        fee = raw.get("fee") or {}
        return OrderResult(
            id=str(raw["id"]),
            symbol=raw["symbol"],
            side=raw["side"],
            type=raw["type"],
            amount=float(raw["amount"]),
            price=float(raw["price"]) if raw.get("price") is not None else None,
            filled=float(raw.get("filled", raw.get("amount", 0.0))),
            status=raw["status"],
            timestamp=_ms_to_dt(raw.get("timestamp")),
            fee_cost=float(fee["cost"]) if fee.get("cost") is not None else None,
            fee_currency=fee.get("currency"),
        )