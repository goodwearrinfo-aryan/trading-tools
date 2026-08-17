"""Diagnostic: how often does each signal condition hold, in isolation and
combined, over real historical data — and what's the actual time-gap between
an RSI+trend setup and the nearest MACD histogram cross? Read-only — fetches
candles, computes indicators, prints stats. Does not run the strategy loop or
place orders.

Usage:
    uv run python scripts/diagnose_signals.py --days 90
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import get_settings
from src.exchange.adapter import ExchangeAdapter
from src.data.indicators import compute_macd, compute_rsi
from src.strategy.signals import _trend_up, _trend_down


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--pair", type=str, default=None)
    args = p.parse_args()

    settings = get_settings()
    pair = args.pair or settings.pairs[0]
    now_ms = int(time.time() * 1000)
    since_ms = now_ms - args.days * 24 * 60 * 60 * 1000

    adapter = ExchangeAdapter.from_settings(settings, sandbox=False)
    try:
        candles_15m = await adapter.fetch_ohlcv_range(
            pair, settings.timeframe, since_ms=since_ms, until_ms=now_ms,
        )
        candles_1h = await adapter.fetch_ohlcv_range(
            pair, settings.trend_timeframe, since_ms=since_ms, until_ms=now_ms,
        )
    finally:
        await adapter.close()

    print(f"pair={pair} n_15m={len(candles_15m)} n_1h={len(candles_1h)}")

    closes_15m = [c.close for c in candles_15m]
    min_len = settings.macd_slow + settings.macd_signal + 2

    # --- single pass: histogram, rsi, trend per bar (each O(n), computed once) ---
    histograms: list[float | None] = [None] * len(candles_15m)
    rsis: list[float | None] = [None] * len(candles_15m)
    ups: list[bool] = [False] * len(candles_15m)
    downs: list[bool] = [False] * len(candles_15m)

    for i in range(min_len, len(candles_15m)):
        window_15 = closes_15m[: i + 1]
        cur_ts = candles_15m[i].timestamp
        window_1h = [c.close for c in candles_1h if c.timestamp <= cur_ts]
        if len(window_1h) < settings.trend_ema + 2:
            continue
        macd = compute_macd(window_15, fast=settings.macd_fast, slow=settings.macd_slow, signal_period=settings.macd_signal)
        rsi = compute_rsi(window_15, period=settings.rsi_period)
        if macd is None or rsi is None:
            continue
        histograms[i] = macd["histogram"]
        rsis[i] = rsi
        ups[i] = _trend_up(window_1h, settings.trend_ema)
        downs[i] = _trend_down(window_1h, settings.trend_ema)

    valid_idx = [i for i in range(len(candles_15m)) if histograms[i] is not None]
    print(f"steps_evaluated={len(valid_idx)}")

    # cross-up / cross-down event indices (same-bar, vs the immediately prior valid bar)
    cross_up_idx: list[int] = []
    cross_down_idx: list[int] = []
    for pos in range(1, len(valid_idx)):
        i, prev_i = valid_idx[pos], valid_idx[pos - 1]
        h, hp = histograms[i], histograms[prev_i]
        if hp <= 0 < h:
            cross_up_idx.append(i)
        if hp >= 0 > h:
            cross_down_idx.append(i)

    print(f"macd_cross_up_events={len(cross_up_idx)}  macd_cross_down_events={len(cross_down_idx)}")

    buy_setup_idx = [i for i in valid_idx if rsis[i] < settings.rsi_oversold and ups[i]]
    sell_setup_idx = [i for i in valid_idx if rsis[i] > settings.rsi_overbought and downs[i]]
    print(f"BUY setups (rsi_oversold AND trend_up)={len(buy_setup_idx)}")
    print(f"SELL setups (rsi_overbought AND trend_down)={len(sell_setup_idx)}")

    def nearest_gap(setup_idx: list[int], event_idx: list[int]) -> list[int]:
        if not event_idx:
            return [10**9] * len(setup_idx)
        gaps = []
        for s in setup_idx:
            gaps.append(min(abs(s - e) for e in event_idx))
        return gaps

    def nearest_signed_gap(setup_idx: list[int], event_idx: list[int]) -> list[int]:
        """setup_idx - nearest_event_idx. Positive = cross happened BEFORE the
        setup bar (a backward-looking window would catch it). Negative = cross
        happens AFTER (a backward-looking window can never catch it)."""
        if not event_idx:
            return []
        out = []
        for s in setup_idx:
            nearest = min(event_idx, key=lambda e: abs(s - e))
            out.append(s - nearest)
        return out

    buy_gaps = nearest_gap(buy_setup_idx, cross_up_idx)
    sell_gaps = nearest_gap(sell_setup_idx, cross_down_idx)

    def summarize(name: str, gaps: list[int]) -> None:
        if not gaps:
            print(f"{name}: no setups to measure")
            return
        print(
            f"{name}: n={len(gaps)} min={min(gaps)} median={statistics.median(gaps):.1f} "
            f"mean={statistics.mean(gaps):.1f} max={max(gaps)} bars "
            f"(bars_within_3={sum(g<=3 for g in gaps)} within_10={sum(g<=10 for g in gaps)} "
            f"within_50={sum(g<=50 for g in gaps)})"
        )

    summarize("BUY gap (setup -> nearest macd cross-up, in 15m bars)", buy_gaps)
    summarize("SELL gap (setup -> nearest macd cross-down, in 15m bars)", sell_gaps)

    buy_signed = nearest_signed_gap(buy_setup_idx, cross_up_idx)
    sell_signed = nearest_signed_gap(sell_setup_idx, cross_down_idx)
    if buy_signed:
        before = sum(g > 0 for g in buy_signed)
        after = sum(g < 0 for g in buy_signed)
        same = sum(g == 0 for g in buy_signed)
        print(f"BUY direction: cross_before_setup={before} cross_after_setup={after} same_bar={same}")
    if sell_signed:
        before = sum(g > 0 for g in sell_signed)
        after = sum(g < 0 for g in sell_signed)
        same = sum(g == 0 for g in sell_signed)
        print(f"SELL direction: cross_before_setup={before} cross_after_setup={after} same_bar={same}")

    # --- corrected hypothesis: trigger ON the cross, check RSI was recently
    # oversold/overbought and trend is up/down NOW (at the cross bar). ---
    rsi_oversold_idx = set(i for i in valid_idx if rsis[i] < settings.rsi_oversold)
    rsi_overbought_idx = set(i for i in valid_idx if rsis[i] > settings.rsi_overbought)

    for window in (3, 5, 10, 15, 20):
        buy_hits = 0
        for e in cross_up_idx:
            recent_oversold = any((e - k) in rsi_oversold_idx for k in range(0, window + 1))
            if recent_oversold and ups[e]:
                buy_hits += 1
        sell_hits = 0
        for e in cross_down_idx:
            recent_overbought = any((e - k) in rsi_overbought_idx for k in range(0, window + 1))
            if recent_overbought and downs[e]:
                sell_hits += 1
        print(f"corrected (trigger=cross, rsi-lookback={window} bars): BUY={buy_hits} SELL={sell_hits}")


if __name__ == "__main__":
    asyncio.run(main())
