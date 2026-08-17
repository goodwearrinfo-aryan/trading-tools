"""Backtest engine.

Replays historical candles through the strategy. Fills at synthetic bid/ask +
slippage (NOT mid) per the small-edges-die-on-spread lesson carried over from
the polymarket book.

Honest backtest, by construction:
  - Every fill pays the spread (configurable, in bps)
  - Equity curve + drawdown are tracked
  - No "clean stop fills" / "fill at trigger" fictions

For now: simple in/out signal handling. A signal opens a position; an
opposite signal (or end of data) closes it. Position sizing is fixed
(not using risk manager — keeps the backtest deterministic and fast).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from src.exchange.adapter import Candle
from src.strategy.signals import Side, generate_signal


@dataclass(frozen=True, slots=True)
class BacktestTrade:
    pair: str
    side: str
    entry_ts: datetime
    entry_price: float
    exit_ts: datetime
    exit_price: float
    qty: float
    pnl: float            # realized P&L in quote currency (after spread + fees)
    spread_cost: float    # dollars paid in spread


@dataclass
class BacktestResult:
    pair: str
    initial_cash: float
    final_equity: float
    num_trades: int
    winning_trades: int
    losing_trades: int
    total_pnl: float
    max_drawdown: float
    sharpe: float
    trades: list[BacktestTrade] = field(default_factory=list)

    @property
    def win_rate(self) -> float:
        if self.num_trades == 0:
            return 0.0
        return self.winning_trades / self.num_trades

    def summary(self) -> str:
        return (
            f"pair={self.pair} trades={self.num_trades} "
            f"win_rate={self.win_rate:.1%} total_pnl=${self.total_pnl:+.2f} "
            f"max_dd={self.max_drawdown:.2%} sharpe={self.sharpe:.2f} "
            f"final_eq=${self.final_equity:,.2f}"
        )


class Backtester:
    """Walk-forward backtester on aligned 15m + 1h candle arrays."""

    def __init__(
        self,
        initial_cash: float = 10_000.0,
        *,
        slippage_pct: float = 0.0,
        spread_bps: float = 5.0,         # 5 bps half-spread default
        fee_rate: float = 0.001,
        position_pct: float = 0.25,      # fixed sizing: 25% of equity per trade
        rsi_period: int = 14,
        rsi_oversold: float = 30.0,
        rsi_overbought: float = 70.0,
        trend_ema: int = 200,
    ) -> None:
        self.initial_cash = initial_cash
        self.slippage_pct = slippage_pct
        self.spread_bps = spread_bps
        self.fee_rate = fee_rate
        self.position_pct = position_pct
        self.rsi_period = rsi_period
        self.rsi_oversold = rsi_oversold
        self.rsi_overbought = rsi_overbought
        self.trend_ema = trend_ema

    def run(
        self,
        *,
        candles_15m: list[Candle],
        candles_1h: list[Candle],
        pair: str = "BTC/USDT",
    ) -> BacktestResult:
        if not candles_15m or not candles_1h:
            raise ValueError("need both candles_15m and candles_1h")

        cash = self.initial_cash
        position_qty = 0.0
        position_side: str | None = None
        entry_price = 0.0
        entry_ts: datetime | None = None
        entry_spread_cost = 0.0

        trades: list[BacktestTrade] = []
        equity_curve: list[float] = [cash]
        peak = cash

        half_spread_frac = self.spread_bps / 10_000.0 / 2.0  # half-spread as fraction

        # Iterate through 15m candles, generating signals on each step.
        # We need a sliding window of 15m + 1h.
        for i in range(len(candles_15m)):
            # Use candles up to i (inclusive) — but signal generation
            # needs the candle before "current" to be the last closed one.
            # Simplest: feed all candles so far, last_closed() drops the latest.
            window_15 = candles_15m[: i + 1]
            # 1h candles: pick those whose ts <= current 15m candle ts
            cur_ts = candles_15m[i].timestamp
            window_1h = [c for c in candles_1h if c.timestamp <= cur_ts]

            if len(window_15) < 50 or len(window_1h) < 50:
                continue

            sig = generate_signal(
                window_15, window_1h,
                pair=pair,
                rsi_period=self.rsi_period,
                rsi_oversold=self.rsi_oversold,
                rsi_overbought=self.rsi_overbought,
                trend_ema=self.trend_ema,
            )

            close = candles_15m[i].close
            bid = close * (1.0 - half_spread_frac)
            ask = close * (1.0 + half_spread_frac)

            if sig is None:
                # No signal. Mark-to-market for equity curve.
                eq = _mark_to_market(cash, position_qty, position_side, bid, ask)
                equity_curve.append(eq)
                peak = max(peak, eq)
                continue

            # Signal fires. Open or flip position.
            target_side = sig.side.value
            if position_side is None:
                # Open
                fill_price = ask if target_side == "buy" else bid
                fill_price *= (1.0 + self.slippage_pct) if target_side == "buy" else (1.0 - self.slippage_pct)
                notional = cash * self.position_pct
                if notional < 1.0:
                    continue  # too small to trade
                qty = notional / fill_price
                fee = notional * self.fee_rate
                spread_cost = notional * (self.spread_bps / 10_000.0)
                cash += _open_cash_delta(target_side, notional, fee)
                position_qty = qty
                position_side = target_side
                entry_price = fill_price
                entry_ts = candles_15m[i].timestamp
                entry_spread_cost = spread_cost
            elif position_side != target_side:
                # Flip: close current, open opposite
                exit_price = bid if position_side == "buy" else ask
                exit_price *= (1.0 - self.slippage_pct) if position_side == "buy" else (1.0 + self.slippage_pct)
                exit_notional = position_qty * exit_price
                exit_fee = exit_notional * self.fee_rate
                if position_side == "buy":
                    pnl = (exit_price - entry_price) * position_qty - exit_fee
                else:
                    pnl = (entry_price - exit_price) * position_qty - exit_fee
                cash += _close_cash_delta(position_side, exit_notional, exit_fee)
                trades.append(BacktestTrade(
                    pair=pair, side=position_side,
                    entry_ts=entry_ts, entry_price=entry_price,
                    exit_ts=candles_15m[i].timestamp, exit_price=exit_price,
                    qty=position_qty, pnl=pnl, spread_cost=entry_spread_cost,
                ))
                # Open new position
                fill_price = ask if target_side == "buy" else bid
                fill_price *= (1.0 + self.slippage_pct) if target_side == "buy" else (1.0 - self.slippage_pct)
                notional = cash * self.position_pct
                if notional < 1.0:
                    position_qty = 0.0
                    position_side = None
                else:
                    qty = notional / fill_price
                    fee = notional * self.fee_rate
                    spread_cost = notional * (self.spread_bps / 10_000.0)
                    cash += _open_cash_delta(target_side, notional, fee)
                    position_qty = qty
                    position_side = target_side
                    entry_price = fill_price
                    entry_ts = candles_15m[i].timestamp
                    entry_spread_cost = spread_cost

            # Mark to market
            eq = _mark_to_market(cash, position_qty, position_side, bid, ask)
            equity_curve.append(eq)
            peak = max(peak, eq)

        # Close any open position at the last candle
        if position_side is not None and candles_15m:
            last = candles_15m[-1]
            exit_price = last.close * (1.0 - half_spread_frac) if position_side == "buy" else last.close * (1.0 + half_spread_frac)
            exit_notional = position_qty * exit_price
            exit_fee = exit_notional * self.fee_rate
            if position_side == "buy":
                pnl = (exit_price - entry_price) * position_qty - exit_fee
            else:
                pnl = (entry_price - exit_price) * position_qty - exit_fee
            cash += _close_cash_delta(position_side, exit_notional, exit_fee)
            trades.append(BacktestTrade(
                pair=pair, side=position_side,
                entry_ts=entry_ts or last.timestamp, entry_price=entry_price,
                exit_ts=last.timestamp, exit_price=exit_price,
                qty=position_qty, pnl=pnl, spread_cost=entry_spread_cost,
            ))

        final_equity = cash
        winning = sum(1 for t in trades if t.pnl > 0)
        losing = sum(1 for t in trades if t.pnl <= 0)
        total_pnl = sum(t.pnl for t in trades)
        max_dd = _max_drawdown(equity_curve)

        # Sharpe on per-trade returns (simple, not annualized)
        if len(trades) > 1:
            rets = [t.pnl / max(self.initial_cash, 1.0) for t in trades]
            mean = sum(rets) / len(rets)
            var = sum((r - mean) ** 2 for r in rets) / max(len(rets) - 1, 1)
            sharpe = (mean / math.sqrt(var)) * math.sqrt(len(rets)) if var > 0 else 0.0
        else:
            sharpe = 0.0

        return BacktestResult(
            pair=pair,
            initial_cash=self.initial_cash,
            final_equity=final_equity,
            num_trades=len(trades),
            winning_trades=winning,
            losing_trades=losing,
            total_pnl=total_pnl,
            max_drawdown=max_dd,
            sharpe=sharpe,
            trades=trades,
        )


def _open_cash_delta(side: str, notional: float, fee: float) -> float:
    """Cash change from OPENING a position. A long spends cash to buy; a
    short receives proceeds from selling (borrowed) units, less the fee."""
    return -(notional + fee) if side == "buy" else (notional - fee)


def _close_cash_delta(side: str, exit_notional: float, exit_fee: float) -> float:
    """Cash change from CLOSING a position. Closing a long (selling) returns
    proceeds; closing a short (buying back to cover) costs cash."""
    return (exit_notional - exit_fee) if side == "buy" else -(exit_notional + exit_fee)


def _mark_to_market(cash: float, qty: float, side: str | None, bid: float, ask: float) -> float:
    """Unrealized equity while a position is open. A long's value rises with
    price (cash + qty*price); a short's value falls with price (cash -
    qty*price, since covering later costs more as price rises)."""
    if side == "buy":
        return cash + qty * bid
    if side == "sell":
        return cash - qty * ask
    return cash


def _max_drawdown(equity_curve: list[float]) -> float:
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]
    max_dd = 0.0
    for v in equity_curve:
        peak = max(peak, v)
        if peak > 0:
            dd = (peak - v) / peak
            max_dd = max(max_dd, dd)
    return max_dd