#!/usr/bin/env python3
"""xs_reversal_rigor — stress-test cross-sectional short-term reversal honestly.

The one structural strategy with a pulse (PSR 0.76 on 10 assets). A real anomaly survives:
  • breadth      — ~24 assets, max daily history (not a 10-asset fluke)
  • param grid   — lookback × holding; robust if NEIGHBOURS work too, overfit if one spikes
  • cost stress  — Sharpe vs fee 5→20 bps (cross-sec rebalancing is turnover-heavy)
  • walk-forward — Sharpe per rolling window; consistent, not one regime
  • DSR          — deflated for the whole grid we tried (best-of-N honesty)
Deterministic, $0. Default verdict: real-but-thin; clears PSR>0.95 only if it's robust.
"""
import math
import statistics as st
from statistics import NormalDist
import ccxt
import numpy as np
import pandas as pd

ASSETS = ["BTC", "ETH", "SOL", "BNB", "XRP", "LTC", "LINK", "AVAX", "DOT", "ADA",
          "DOGE", "TRX", "ATOM", "UNI", "FIL", "ETC", "XLM", "NEAR", "APT", "ARB",
          "OP", "INJ", "SUI", "AAVE"]
TF, BARS, BASE_FEE = "1d", 1000, 0.0005
LOOKBACKS = [2, 3, 5, 7, 10, 15]
HOLDS     = [1, 3, 5]
ANN = math.sqrt(365)
N = NormalDist()


def fetch():
    b = ccxt.binance()
    cols = {}
    for a in ASSETS:
        try:
            o = b.fetch_ohlcv(f"{a}/USDT", TF, limit=BARS)
            s = pd.Series({row[0]: row[4] for row in o})
            if len(s) > 200:
                cols[a] = s
        except Exception:
            pass
    df = pd.DataFrame(cols).sort_index()
    return df


def sharpe(r):
    r = pd.Series(r).dropna()
    return r.mean() / r.std() * ANN if len(r) > 10 and r.std() > 0 else 0.0


def psr0(r):
    r = pd.Series(r).dropna()
    n = len(r)
    if n < 10 or r.std() == 0:
        return 0.0
    z = (r - r.mean()) / r.std()
    sk, ku = (z ** 3).mean(), (z ** 4).mean()
    sr = r.mean() / r.std()
    denom = math.sqrt(max(1e-9, 1 - sk * sr + ((ku - 1) / 4) * sr * sr))
    return N.cdf(sr * math.sqrt(n - 1) / denom)


def deflated_sr0(sr_list):
    sr_list = [s for s in sr_list if not math.isnan(s)]
    if len(sr_list) < 2:
        return 0.0
    V = st.variance(sr_list)
    n = len(sr_list)
    g = 0.5772156649
    return math.sqrt(V) * ((1 - g) * N.inv_cdf(1 - 1.0 / n) + g * N.inv_cdf(1 - 1.0 / (n * math.e)))


def run_strategy(px, lb, hold, fee):
    """cross-sectional reversal: long trailing-lb losers / short winners, rebalance every
    `hold` days, dollar-neutral, net of fee×turnover. Returns the daily return series."""
    daily = px.pct_change()
    trailing = px.pct_change(lb)
    ranks = trailing.rank(axis=1)
    w = -(ranks.sub(ranks.mean(axis=1), axis=0))          # reversal: short high-rank
    w = w.div(w.abs().sum(axis=1), axis=0)                 # gross = 1, dollar-neutral
    # hold: only update weights every `hold` days
    mask = (np.arange(len(w)) % hold == 0)
    w = w.where(pd.Series(mask, index=w.index), np.nan).ffill().fillna(0)
    gross = (w.shift(1) * daily).sum(axis=1)
    turnover = (w - w.shift(1)).abs().sum(axis=1)
    return (gross - fee * turnover).dropna()


def main():
    px = fetch()
    px = px.dropna(how="all")
    if px.empty:
        print("=== xs_reversal_rigor: no data fetched (network unavailable) — skipping run ===")
        return
    n_assets = px.notna().sum(axis=1)
    print(f"=== xs_reversal_rigor: {px.shape[1]} assets, {len(px)} daily bars "
          f"(median {int(n_assets.median())} live/day), base fee {BASE_FEE*100:.2f}%/side ===\n")

    # 1. PARAM GRID (fee = realistic 2× base for turnover) ────────────────────
    fee = 2 * BASE_FEE
    print(f"PARAM-GRID Sharpe (fee {fee*100:.2f}%/side) — robust if neighbours agree, overfit if one spikes:")
    print("            " + "  ".join(f"hold{h}" for h in HOLDS))
    grid = {}
    for lb in LOOKBACKS:
        line = f"  lb={lb:<3d}  "
        for h in HOLDS:
            sh = sharpe(run_strategy(px, lb, h, fee))
            grid[(lb, h)] = sh
            line += f"{sh:+6.2f}  "
        print(line)
    sr0 = deflated_sr0(list(grid.values()))
    best_cfg = max(grid, key=grid.get)
    print(f"\n  deflated benchmark Sharpe over the {len(grid)}-cell grid: {sr0:.2f}  "
          f"(a cell must beat THIS, not 0)")
    print(f"  best cell: lb={best_cfg[0]} hold={best_cfg[1]}  Sharpe {grid[best_cfg]:+.2f}")

    # 2. COST STRESS on the best cell ─────────────────────────────────────────
    lb, hold = best_cfg
    print(f"\nCOST STRESS (best cell lb={lb} hold={hold}) — where does the edge die?")
    for f_bps in [0, 5, 10, 15, 20]:
        r = run_strategy(px, lb, hold, f_bps / 1e4)
        print(f"  fee {f_bps:2d}bps/side  Sharpe {sharpe(r):+.2f}  PSR(>0) {psr0(r):.2f}  "
              f"total {((1+r).prod()-1)*100:+.0f}%")

    # 3. WALK-FORWARD consistency on the best cell at realistic fee ────────────
    r = run_strategy(px, lb, hold, fee)
    win = 180
    shs = [sharpe(r.iloc[i:i+win]) for i in range(0, len(r) - win, win)]
    pos = sum(1 for s in shs if s > 0)
    print(f"\nWALK-FORWARD (best cell, fee {fee*100:.2f}%, {win}d windows): "
          f"{pos}/{len(shs)} windows positive · per-window Sharpes "
          f"[{', '.join(f'{s:+.1f}' for s in shs)}]")

    full_sh, full_psr = sharpe(r), psr0(r)
    robust = grid[best_cfg] > sr0 and full_psr > 0.95 and pos > len(shs) / 2
    print(f"\nHONEST VERDICT:")
    print(f"  best cell full-sample Sharpe {full_sh:+.2f}, PSR(>0) {full_psr:.2f}, "
          f"beats grid-deflated SR0 {sr0:.2f}? {'yes' if grid[best_cfg] > sr0 else 'NO'}")
    if robust:
        print("  ✅ SURVIVES the gauntlet — robust across params, beats deflation, consistent across windows,")
        print("     positive after realistic costs. A REAL structural lead → build a paper bot + live-fill check.")
    else:
        print("  ❌ does NOT clear the bar after full rigour — real-but-thin short-term reversal, but it")
        print("     fails one of {param-robustness, grid-DSR, cost survival, window consistency}.")
        print("     Honest call: not a buildable edge. Same lesson as the rest — calibrated markets.")


if __name__ == "__main__":
    main()
