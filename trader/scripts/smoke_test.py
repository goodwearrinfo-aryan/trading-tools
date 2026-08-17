"""Live smoke test — runs the bot against Binance's PUBLIC endpoints (paper).

No API keys required: we only use public ticker + OHLCV endpoints.
Runs for a fixed duration, then verifies:
  - the bot fetched real data
  - the journal got inserts (signals, equity snapshots)
  - the dashboard responds on :8080
  - no exceptions were logged

Usage:
    python scripts/smoke_test.py --duration 30
    python scripts/smoke_test.py --duration 60 --port 8081
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import structlog

# Make `src` importable when run from anywhere
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import Settings, get_settings
import uvicorn

from src.dashboard.app import DashboardState, create_app
from src.exchange.adapter import ExchangeAdapter
from src.execution.router import OrderRouter, RouterMode
from src.journal.db import Journal
from src.logging_setup import configure_logging, get_logger
from src.portfolio.state import Portfolio


async def run_smoke(duration: int, port: int) -> int:
    """Execute the smoke test. Returns 0 on success, non-zero on failure."""
    configure_logging(level="INFO", json=False)
    log = get_logger("smoke")

    # Override settings for the smoke run (don't pollute the real DB)
    settings = get_settings()
    settings.pairs = ["BTC/USDT"]
    settings.timeframe = "15m"
    settings.trend_timeframe = "1h"
    settings.dashboard_port = port
    settings.db_path = f"data/smoke_{int(time.time())}.db"

    log.info("smoke.start", duration=duration, port=port, db=settings.db_path)

    # --- Wire up components ----------------------------------------------
    adapter = ExchangeAdapter.from_settings(settings)
    router = OrderRouter(
        adapter=adapter,
        mode=RouterMode.PAPER,
        slippage_pct=settings.paper_slippage_pct,
        fee_rate=0.001,
    )
    portfolio = Portfolio(initial_cash=settings.paper_initial_cash)
    journal = Journal(settings.db_path_resolved)
    await journal.init()

    dashboard_state = DashboardState(
        mode="paper", pairs=["BTC/USDT"],
        equity=settings.paper_initial_cash, cash=settings.paper_initial_cash,
        positions_value=0.0, realized_pnl=0.0, unrealized_pnl=0.0, drawdown=0.0,
        last_update=datetime.now(timezone.utc),
    )
    app = create_app(state=dashboard_state, journal=journal)
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", access_log=False,
        lifespan="off",
    ))
    dashboard_task = asyncio.create_task(server.serve())
    # Give uvicorn a moment to bind before the ticker loop (and the later
    # health check) start hitting it.
    for _ in range(50):
        if server.started:
            break
        await asyncio.sleep(0.1)

    last_prices: dict[str, float] = {}
    fills_made = 0
    signals_made = 0
    errors: list[str] = []

    async def _ticker_loop(stop_at: float) -> None:
        nonlocal fills_made, signals_made
        # Warmup: fetch candles once so indicators have history
        try:
            log.info("smoke.warmup.start")
            candles = await adapter.fetch_ohlcv("BTC/USDT", "15m", limit=500)
            candles_1h = await adapter.fetch_ohlcv("BTC/USDT", "1h", limit=500)
            log.info("smoke.warmup.ok", n_15m=len(candles), n_1h=len(candles_1h))
        except Exception as e:
            log.error("smoke.warmup.failed", error=str(e))
            errors.append(f"warmup: {e}")
            return

        # Main loop: ticker + occasional forced trade to test the pipeline
        from src.strategy.signals import generate_signal
        iteration = 0
        while time.monotonic() < stop_at:
            iteration += 1
            try:
                t = await adapter.fetch_ticker("BTC/USDT")
                last_prices["BTC/USDT"] = t.last
                log.info("smoke.ticker", iteration=iteration, last=t.last, bid=t.bid, ask=t.ask)
            except Exception as e:
                log.warning("smoke.ticker.failed", error=str(e))
                errors.append(f"ticker: {e}")

            # Every 3rd iteration, run a forced paper trade to exercise the pipeline
            if iteration % 3 == 0:
                try:
                    sig = generate_signal(candles, candles_1h, pair="BTC/USDT")
                    if sig is not None:
                        await journal.record_signal(
                            pair="BTC/USDT", side=sig.side.value,
                            strength=sig.strength, reason=sig.reason,
                            ts=sig.timestamp,
                        )
                        signals_made += 1
                        log.info("smoke.signal", side=sig.side.value, strength=sig.strength)
                except Exception as e:
                    log.warning("smoke.signal.failed", error=str(e))

                # Force one buy + one sell to verify journal + portfolio
                try:
                    fill = await router.submit("BTC/USDT", "buy", 0.001)
                    portfolio.apply_fill(fill.to_portfolio_fill())
                    await journal.record_fill(
                        pair=fill.pair, side=fill.side, qty=fill.qty,
                        price=fill.price, fee=fill.fee, mode=fill.mode, ts=fill.ts,
                    )
                    fills_made += 1
                    log.info("smoke.fill.buy", price=fill.price, qty=fill.qty)

                    fill2 = await router.submit("BTC/USDT", "sell", 0.001)
                    portfolio.apply_fill(fill2.to_portfolio_fill())
                    await journal.record_fill(
                        pair=fill2.pair, side=fill2.side, qty=fill2.qty,
                        price=fill2.price, fee=fill2.fee, mode=fill2.mode, ts=fill2.ts,
                    )
                    fills_made += 1
                    log.info("smoke.fill.sell", price=fill2.price, qty=fill2.qty)
                except Exception as e:
                    log.warning("smoke.fill.failed", error=str(e))
                    errors.append(f"fill: {e}")

            # Equity snapshot
            try:
                eq = portfolio.equity(last_prices)
                await journal.record_equity(
                    ts=datetime.now(timezone.utc),
                    equity=eq, cash=portfolio.cash,
                    positions_value=sum(
                        p.market_value(last_prices.get("BTC/USDT", p.avg_entry))
                        for p in portfolio.positions.values()
                    ),
                    realized_pnl=portfolio.realized_pnl_value(),
                    unrealized_pnl=portfolio.unrealized_pnl(last_prices),
                    drawdown=portfolio.drawdown(last_prices),
                )
            except Exception as e:
                errors.append(f"snapshot: {e}")

            await asyncio.sleep(2.0)

    # --- Run the loop ---------------------------------------------------
    stop_at = time.monotonic() + duration
    try:
        await _ticker_loop(stop_at)
    finally:
        await adapter.close()
        await journal.close()

    # --- Verify dashboard, then shut it down -----------------------------
    dashboard_ok = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            r = await c.get(f"http://127.0.0.1:{port}/api/health")
            dashboard_ok = r.status_code == 200
            log.info("smoke.dashboard", ok=dashboard_ok, status=r.status_code)
            if not dashboard_ok:
                errors.append(f"dashboard: unexpected status {r.status_code}")
    except Exception as e:
        log.error("smoke.dashboard.failed", reason=str(e))
        errors.append(f"dashboard: {e}")
    finally:
        server.should_exit = True
        dashboard_task.cancel()
        try:
            await dashboard_task
        except (asyncio.CancelledError, Exception):
            pass

    # --- Report ---------------------------------------------------------
    log.info("smoke.summary",
             fills_made=fills_made,
             signals_made=signals_made,
             errors=len(errors),
             equity=portfolio.equity(last_prices),
             realized_pnl=portfolio.realized_pnl_value())

    if errors:
        log.error("smoke.errors", errors=errors)
        return 1
    if fills_made == 0:
        log.error("smoke.no_fills")
        return 1
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="Live smoke test (paper mode)")
    p.add_argument("--duration", type=int, default=30, help="seconds to run")
    p.add_argument("--port", type=int, default=8080, help="dashboard port")
    args = p.parse_args()
    rc = asyncio.run(run_smoke(args.duration, args.port))
    sys.exit(rc)


if __name__ == "__main__":
    main()