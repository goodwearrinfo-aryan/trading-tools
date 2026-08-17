"""CLI entrypoint for the backtester.

Usage:
    uv run python -m src.backtest --days 90
    uv run python -m src.backtest --days 30 --pair ETH/USDT --initial-cash 5000
"""
from __future__ import annotations

import argparse
import asyncio
import time

from src.config import get_settings
from src.exchange.adapter import ExchangeAdapter
from src.logging_setup import configure_logging, get_logger
from src.backtest.engine import Backtester


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    configure_logging(level="INFO", json=False)
    log = get_logger("backtest")

    pair = args.pair or settings.pairs[0]
    now_ms = int(time.time() * 1000)
    since_ms = now_ms - args.days * 24 * 60 * 60 * 1000

    # Backtesting only ever reads OHLCV history — it never places orders —
    # so it's safe to pull from mainnet (full history) instead of testnet
    # (thin, ~few weeks) even though LIVE_TRADING=0. This does NOT affect
    # order execution; that still goes through testnet/paper unless
    # LIVE_TRADING=1 is set for the live trading loop.
    adapter = ExchangeAdapter.from_settings(settings, sandbox=not args.live_data)
    if args.live_data:
        log.info("backtest.data_source", source="mainnet", note="read-only, no orders placed")
    try:
        log.info("backtest.fetch.start", pair=pair, days=args.days)
        candles_15m = await adapter.fetch_ohlcv_range(
            pair, settings.timeframe, since_ms=since_ms, until_ms=now_ms,
        )
        candles_1h = await adapter.fetch_ohlcv_range(
            pair, settings.trend_timeframe, since_ms=since_ms, until_ms=now_ms,
        )
        log.info("backtest.fetch.done", n_15m=len(candles_15m), n_1h=len(candles_1h))
    finally:
        await adapter.close()

    if len(candles_15m) < 50 or len(candles_1h) < 50:
        log.error("backtest.insufficient_data", n_15m=len(candles_15m), n_1h=len(candles_1h))
        return 1

    bt = Backtester(
        initial_cash=args.initial_cash,
        rsi_period=settings.rsi_period,
        rsi_oversold=settings.rsi_oversold,
        rsi_overbought=settings.rsi_overbought,
        trend_ema=settings.trend_ema,
    )
    result = bt.run(candles_15m=candles_15m, candles_1h=candles_1h, pair=pair)

    print(result.summary())
    if result.num_trades < 30:
        print(
            f"NOTE: only {result.num_trades} trades — below the project's n>=30 "
            "gate; treat this result as informal, not a graduation signal."
        )
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Walk-forward backtest (paper, historical)")
    p.add_argument("--days", type=int, default=90, help="days of history to backtest")
    p.add_argument("--pair", type=str, default=None, help="pair to test (default: first configured pair)")
    p.add_argument("--initial-cash", type=float, default=10_000.0)
    p.add_argument(
        "--live-data", action="store_true",
        help="fetch real mainnet history instead of testnet's thin ~few-week "
             "retention (read-only, no orders placed; safe with LIVE_TRADING=0)",
    )
    args = p.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
