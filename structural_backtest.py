#!/usr/bin/env python3
"""structural_backtest — does the STRUCTURAL family have the edge the predictive TA lacked?

strategy_zoo proved 120 predictive TA strategies are a calibrated-market null. This tests
the other thesis honestly, from the same keyless klines, no lookahead:
  • pairs stat-arb  — fade the spread z-score on correlated pairs (rolling β + z from a
    TRAILING window only), dollar-neutral, net of 2 fees/leg.
  • cross-sectional reversal — each day long the worst trailing performers / short the best,
    equal-weight dollar-neutral, daily rebalance net of fees.

Few strategies tested (≈ a handful), so a positive result is far less likely to be a
best-of-N fluke than the predictive zoo — but it still must clear PSR>0. Deterministic, $0.
Honest default: structural mean-reversion is real but THIN and fee/regime-bounded.
"""
import math
import statistics as st
from statistics import NormalDist
import ccxt
import numpy as np
import pandas as pd

ASSETS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT",
          "LTC/USDT", "LINK/USDT", "AVAX/USDT", "DOT/USDT", "ADA/USDT"]
PAIRS  = [("ETH", "BTC"), ("SOL", "ETH"), ("BNB", "BTC"), ("LTC", "BTC"),
          ("AVAX", "SOL"), ("LINK", "ETH"), ("DOT", "ETH"), ("ADA", "BNB")]
TF, BARS, FEE = "1d", 800, 0.0005
W = 60                       # trailing window for β + z (no lookahead)
ENTER, EXIT = 2.0, 0.5
ANN = math.sqrt(365)
N = NormalDist()


def fetch():
    b = ccxt.binance()
    out = {}
    for a in ASSETS:
        try:
            o = b.fetch_ohlcv(a, TF, limit=BARS)
        except Exception:
            continue
        out[a.split("/")[0]] = pd.DataFrame(o, columns=["t", "o", "h", "l", "c", "v"])["c"].reset_index(drop=True)
    return out


def sharpe(r):
    r = pd.Series(r).dropna()
    return r.mean() / r.std() * ANN if len(r) > 10 and r.std() > 0 else 0.0


def psr0(r):
    """PSR vs 0: probability the true (per-bar) Sharpe > 0, skew/kurt adjusted."""
    r = pd.Series(r).dropna()
    n = len(r)
    if n < 10 or r.std() == 0:
        return 0.0
    z = (r - r.mean()) / r.std()
    sk, ku = (z ** 3).mean(), (z ** 4).mean()
    sr = r.mean() / r.std()
    denom = math.sqrt(max(1e-9, 1 - sk * sr + ((ku - 1) / 4) * sr * sr))
    return N.cdf(sr * math.sqrt(n - 1) / denom)


def pairs_statarb(px):
    rets = []
    for A, B in PAIRS:
        if A not in px or B not in px:
            continue
        la, lb = np.log(px[A]), np.log(px[B])
        cov = la.rolling(W).cov(lb)
        var = lb.rolling(W).var()
        beta = (cov / var).clip(-5, 5)
        spread = la - beta * lb
        z = (spread - spread.rolling(W).mean()) / spread.rolling(W).std()
        pos = pd.Series(np.where(z < -ENTER, 1.0, np.where(z > ENTER, -1.0,
                        np.where(z.abs() < EXIT, 0.0, np.nan))), index=z.index).ffill().fillna(0)
        spread_ret = px[A].pct_change() - beta * px[B].pct_change()       # hedged
        r = pos.shift(1) * spread_ret - 2 * FEE * pos.diff().abs()        # 2 legs
        rets.append(r)
    port = pd.concat(rets, axis=1).mean(axis=1)                          # equal-weight pairs
    return port


def cross_sectional_reversal(px, lookback=5):
    df = pd.DataFrame(px)
    trailing = df.pct_change(lookback)
    daily = df.pct_change()
    # rank cross-sectionally each day; reversal = long worst / short best, dollar-neutral
    ranks = trailing.rank(axis=1)
    n = ranks.notna().sum(axis=1)
    w = -(ranks.sub(ranks.mean(axis=1), axis=0))                         # demeaned ranks
    w = w.div(w.abs().sum(axis=1), axis=0).fillna(0)                     # gross-1 normalize
    gross = (w.shift(1) * daily).sum(axis=1)
    turnover = (w - w.shift(1)).abs().sum(axis=1)
    return gross - FEE * turnover


def report(name, r, n_trials):
    r = pd.Series(r).dropna()
    sh = sharpe(r)
    tot = (1 + r.fillna(0)).prod() - 1
    p = psr0(r)
    dd = (1 + r.fillna(0)).cumprod()
    mdd = (dd / dd.cummax() - 1).min()
    verdict = "EDGE-ish (PSR>0.95)" if p > 0.95 else ("weak/positive" if sh > 0 else "NULL/negative")
    print(f"  {name:24s} Sharpe {sh:+.2f}  total {tot*100:+6.1f}%  maxDD {mdd*100:5.1f}%  "
          f"PSR(>0) {p:.2f}  → {verdict}")
    return sh, p


def main():
    px = fetch()
    if not px:
        print("=== structural_backtest: no data fetched (network unavailable) — skipping run ===")
        return
    print(f"=== structural_backtest: {len(ASSETS)} assets, {BARS} daily bars, fee {FEE*100:.2f}%/side, "
          f"trailing window {W}d (no lookahead) ===\n")
    results = []
    results.append(("pairs_statarb", *report("pairs stat-arb", pairs_statarb(px), 1)))
    results.append(("xs_reversal_5d", *report("cross-sec reversal (5d)", cross_sectional_reversal(px, 5), 1)))
    results.append(("xs_reversal_1d", *report("cross-sec reversal (1d)", cross_sectional_reversal(px, 1), 1)))
    best = max(results, key=lambda x: x[2])  # by PSR
    print(f"\nHONEST READ:")
    print(f"  • only {len(results)} structural strategies tested (vs 120 predictive) → far less best-of-N risk.")
    any_edge = any(p > 0.95 for _, _, p in results)
    print(f"  • best: {best[0]} (Sharpe {best[1]:+.2f}, PSR {best[2]:.2f})")
    print(f"\n  VERDICT: " + (
        "a structural strategy clears PSR>0.95 — a REAL lead; confirm walk-forward + live fills before belief."
        if any_edge else
        "no structural strategy clears PSR>0.95 either — mean-reversion is real but thin/fee-eaten here. "
        "Matches the live edge-bots' honest prior: hypotheses, not banked edges."))


if __name__ == "__main__":
    main()
