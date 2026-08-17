"""Main async event loop.

Orchestrates:
  - ticker poller (1s cadence)   — fetches bid/ask/last, updates dashboard state
  - candle poller (15m cadence) — fetches 15m + 1h candles, generates signals
  - signal -> risk check -> order router -> portfolio -> journal pipeline
  - equity snapshot every N seconds (for the dashboard chart)
  - FastAPI dashboard on :8080 (localhost only)

Graceful shutdown on SIGINT/SIGTERM.
"""
from __future__ import annotations

import asyncio
import signal
from datetime import datetime, timezone
from typing import Any

import uvicorn

from src.config import get_settings
from src.data.buffer import CandleBuffer
from src.data.candle_export import export_all
from src.dashboard.app import DashboardState, create_app
from src.exchange.adapter import ExchangeAdapter
from src.execution.router import OrderRouter, RouterMode
from src.journal.db import Journal
from src.logging_setup import configure_logging, get_logger
from src.portfolio.state import Portfolio
from src.risk.manager import RiskManager
from src.strategy.signals import generate_signal


class TraderBot:
    """Wires all the components together. Run with `await bot.run()`."""

    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.log = get_logger("trader.main")
        self.running = False

        # --- components (initialized in start()) -----------------------
        self.adapter: ExchangeAdapter | None = None
        self.router: OrderRouter | None = None
        self.portfolio = Portfolio(initial_cash=settings.paper_initial_cash)
        self.risk = RiskManager(
            risk_per_trade=settings.risk_per_trade,
            max_position_pct=settings.max_position_pct,
            max_drawdown=settings.max_drawdown,
            daily_loss_limit=settings.daily_loss_limit,
            stop_atr_mult=settings.stop_atr_mult,
            take_profit_rr=settings.take_profit_rr,
        )
        self.candles_15m = CandleBuffer(max_size=500)
        self.candles_1h = CandleBuffer(max_size=500)
        self.journal = Journal(settings.db_path_resolved)
        self.dashboard_state = DashboardState(
            mode=settings.mode,
            pairs=list(settings.pairs),
            equity=settings.paper_initial_cash,
            cash=settings.paper_initial_cash,
            positions_value=0.0,
            realized_pnl=0.0,
            unrealized_pnl=0.0,
            drawdown=0.0,
            last_update=datetime.now(timezone.utc),
        )
        self._last_prices: dict[str, float] = {}

    # --- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        """Open network/db resources, prepare for run."""
        self.adapter = ExchangeAdapter.from_settings(self.settings)
        self.router = OrderRouter(
            adapter=self.adapter,
            mode=self.router_mode(),
            slippage_pct=settings_to_slippage(self.settings),
            fee_rate=0.001,
        )
        await self.journal.init()
        self.running = True
        self.log.info("bot.started", mode=self.settings.mode, pairs=self.settings.pairs)

    async def stop(self) -> None:
        """Close everything cleanly."""
        self.running = False
        if self.adapter is not None:
            await self.adapter.close()
        await self.journal.close()
        self.log.info("bot.stopped")

    def router_mode(self) -> RouterMode:
        return RouterMode.LIVE if self.settings.live_trading else RouterMode.PAPER

    async def run(self) -> None:
        """Top-level entrypoint. Launches all coroutines and waits."""
        await self.start()
        try:
            # Initial warm-up: fetch enough candles to compute indicators
            await self._warmup_candles()

            tasks = [
                asyncio.create_task(self._ticker_loop(), name="ticker"),
                asyncio.create_task(self._candle_loop(), name="candles"),
                asyncio.create_task(self._snapshot_loop(), name="snapshot"),
                asyncio.create_task(self._serve_dashboard(), name="dashboard"),
            ]
            await asyncio.gather(*tasks)
        finally:
            await self.stop()

    # --- warmup ----------------------------------------------------------

    async def _warmup_candles(self) -> None:
        """Pre-fetch ~500 candles per pair so indicators have enough history."""
        assert self.adapter is not None
        self.log.info("bot.warmup.start", pairs=self.settings.pairs)
        for pair in self.settings.pairs:
            try:
                candles = await self.adapter.fetch_ohlcv(pair, self.settings.timeframe, limit=500)
                for c in candles:
                    self.candles_15m.update(c, pair=pair)
                candles_1h = await self.adapter.fetch_ohlcv(pair, self.settings.trend_timeframe, limit=500)
                for c in candles_1h:
                    self.candles_1h.update(c, pair=pair)
                self.log.info("bot.warmup.ok", pair=pair, n_15m=len(candles), n_1h=len(candles_1h))
            except Exception as e:
                self.log.warning("bot.warmup.failed", pair=pair, error=str(e))
        self.log.info("bot.warmup.done")

    # --- loops -----------------------------------------------------------

    async def _ticker_loop(self) -> None:
        """Poll ticker for each pair at the configured cadence."""
        assert self.adapter is not None
        while self.running:
            for pair in self.settings.pairs:
                try:
                    t = await self.adapter.fetch_ticker(pair)
                    self._last_prices[pair] = t.last
                except Exception as e:
                    self.log.warning("ticker.fetch_failed", pair=pair, error=str(e))
            await asyncio.sleep(self.settings.poll_interval)

    async def _candle_loop(self) -> None:
        """Fetch candles every 60s and run the strategy.

        Candles are fetched more frequently than they close (15m) so we catch
        each new closed candle promptly. Indicators only run on closed candles.
        """
        assert self.adapter is not None
        # Initial signal pass on warm-up data
        await self._evaluate_all_pairs()

        while self.running:
            for pair in self.settings.pairs:
                try:
                    candles = await self.adapter.fetch_ohlcv(pair, self.settings.timeframe, limit=5)
                    for c in candles:
                        self.candles_15m.update(c, pair=pair)
                    candles_1h = await self.adapter.fetch_ohlcv(pair, self.settings.trend_timeframe, limit=5)
                    for c in candles_1h:
                        self.candles_1h.update(c, pair=pair)
                except Exception as e:
                    self.log.warning("candle.fetch_failed", pair=pair, error=str(e))
            await self._evaluate_all_pairs()
            await asyncio.sleep(60.0)

    async def _evaluate_all_pairs(self) -> None:
        """Run strategy + risk + execution for every watched pair."""
        assert self.router is not None
        for pair in self.settings.pairs:
            try:
                await self._evaluate_pair(pair)
            except Exception as e:
                self.log.warning("evaluate.failed", pair=pair, error=str(e))

    async def _evaluate_pair(self, pair: str) -> None:
        c15 = self.candles_15m.latest(300, pair=pair)
        c1h = self.candles_1h.latest(300, pair=pair)
        if len(c15) < 50 or len(c1h) < 50:
            return  # not enough data

        sig = generate_signal(
            c15, c1h,
            pair=pair,
            rsi_period=self.settings.rsi_period,
            rsi_oversold=self.settings.rsi_oversold,
            rsi_overbought=self.settings.rsi_overbought,
            macd_fast=self.settings.macd_fast,
            macd_slow=self.settings.macd_slow,
            macd_signal=self.settings.macd_signal,
            trend_ema=self.settings.trend_ema,
        )
        if sig is None:
            return
        await self.journal.record_signal(
            pair=sig.pair or pair, side=sig.side.value,
            strength=sig.strength, reason=sig.reason, ts=sig.timestamp,
        )
        self.log.info("signal.generated", pair=pair, side=sig.side.value,
                      strength=sig.strength, reason=sig.reason)

        # Mark-to-market for risk
        last = self._last_prices.get(pair, c15[-1].close)
        # Risk check
        decision = self.risk.evaluate(
            sig, self.portfolio,
            entry_price=last,
            stop_distance=last * 0.01,  # 1% stop for now; refine later with ATR
        )
        if decision.verdict.value == "reject":
            self.log.info("risk.rejected", pair=pair, reason=decision.reason)
            return
        assert decision.sizing is not None

        # Execute via router
        try:
            fill = await self.router.submit(pair, sig.side.value, decision.sizing.qty)
        except Exception as e:
            self.log.warning("router.failed", pair=pair, error=str(e))
            return
        self.portfolio.apply_fill(fill.to_portfolio_fill())
        await self.journal.record_fill(
            pair=fill.pair, side=fill.side, qty=fill.qty, price=fill.price,
            fee=fill.fee, mode=fill.mode, ts=fill.ts,
        )
        self.log.info("fill.executed", pair=pair, side=fill.side, qty=fill.qty,
                      price=fill.price, mode=fill.mode)

    async def _snapshot_loop(self) -> None:
        """Record equity snapshots every 60s for the dashboard + Obsidian mirror
        + shared candle JSON for the polymarket legs (W4)."""
        data_dir = self.settings.db_path_resolved.parent  # ~/trader/data
        while self.running:
            try:
                eq = self.portfolio.equity(self._last_prices)
                unreal = self.portfolio.unrealized_pnl(self._last_prices)
                dd = self.portfolio.drawdown(self._last_prices)
                pos_val = sum(
                    pos.market_value(self._last_prices.get(pair, pos.avg_entry))
                    for pair, pos in self.portfolio.positions.items()
                )
                await self.journal.record_equity(
                    ts=datetime.now(timezone.utc),
                    equity=eq,
                    cash=self.portfolio.cash,
                    positions_value=pos_val,
                    realized_pnl=self.portfolio.realized_pnl_value(),
                    unrealized_pnl=unreal,
                    drawdown=dd,
                )
                self.dashboard_state.equity = eq
                self.dashboard_state.cash = self.portfolio.cash
                self.dashboard_state.positions_value = pos_val
                self.dashboard_state.realized_pnl = self.portfolio.realized_pnl_value()
                self.dashboard_state.unrealized_pnl = unreal
                self.dashboard_state.drawdown = dd
                self.dashboard_state.last_update = datetime.now(timezone.utc)

                # W4: serialize per-pair candle buffers for polymarket legs.
                # Each (pair, timeframe) gets its own JSON file in ~/trader/data/.
                buffers = {
                    (pair, self.settings.timeframe): self.candles_15m
                    for pair in self.settings.pairs
                }
                buffers.update({
                    (pair, self.settings.trend_timeframe): self.candles_1h
                    for pair in self.settings.pairs
                })
                try:
                    export_all(buffers, data_dir)
                except Exception as candle_err:
                    self.log.debug("candle_export.failed", error=str(candle_err))

                # W1/W5: fast mirror into the Obsidian vault (fail-soft).
                # Every 60s cadence; pass last_prices + positions for per-pair view.
                try:
                    from src.dashboard.obsidian_mirror import write_live_note
                    write_live_note(
                        last_prices=self._last_prices,
                        positions=self.portfolio.positions,
                    )
                except Exception as mirror_err:
                    self.log.debug("obsidian_mirror.failed", error=str(mirror_err))
            except Exception as e:
                self.log.warning("snapshot.failed", error=str(e))
            await asyncio.sleep(60.0)

    async def _serve_dashboard(self) -> None:
        """Run FastAPI dashboard on configured port."""
        app = create_app(state=self.dashboard_state, journal=self.journal)
        config = uvicorn.Config(
            app, host="127.0.0.1", port=self.settings.dashboard_port,
            log_level="warning", access_log=False,
        )
        server = uvicorn.Server(config)
        try:
            await server.serve()
        except asyncio.CancelledError:
            server.should_exit = True


def settings_to_slippage(s: Any) -> float:
    """Map paper_slippage_pct from settings to a router slippage_pct."""
    return float(getattr(s, "paper_slippage_pct", 0.0002))


async def main() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json=settings.log_json)
    log = get_logger("trader")
    log.info("boot", mode=settings.mode, live_trading=settings.live_trading,
             pairs=settings.pairs, exchange=settings.exchange)
    if settings.live_trading:
        log.warning("live_trading.enabled", message="REAL MONEY — be careful")

    bot = TraderBot(settings)

    # Signal handling for graceful shutdown
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _stop() -> None:
        log.info("shutdown.signal")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except (NotImplementedError, RuntimeError):
            pass  # Windows or non-main thread

    runner = asyncio.create_task(bot.run())
    stopper = asyncio.create_task(stop_event.wait())
    done, pending = await asyncio.wait(
        {runner, stopper}, return_when=asyncio.FIRST_COMPLETED,
    )
    for t in pending:
        t.cancel()
    await bot.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass