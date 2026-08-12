#!/usr/bin/env python3
"""strategy_zoo — backtest ~100 canonical open-source TA strategies the HONEST way.

The OSS strategy canon (freqtrade / jesse / backtrader / vectorbt all ship these):
SMA/EMA cross, RSI mean-reversion, MACD, Bollinger reversion, Donchian breakout, ROC
momentum, z-score reversion — gridded over params × liquid assets ≈ 100 strategies.

Why the ceremony: running 100 strategies and keeping the best winner is DATA-MINING — at
p<0.05 you EXPECT ~5 to look great by luck. So this does the only thing that gives a real
answer:
  1. select on an IN-SAMPLE (train) slice,
  2. validate survivors OUT-OF-SAMPLE (the slice they were NOT picked on),
  3. net of taker fees,
  4. deflate the best Sharpe with DSR for N trials (López de Prado) — what a lucky
     best-of-100 clears.
Deterministic, $0, no LLM. Default honest verdict: data-mining null (calibrated markets).
"""
import math
import statistics as st
from statistics import NormalDist
import ccxt
import numpy as np
import pandas as pd

ASSETS    = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT"]
TF        = "1d"
BARS      = 800
FEE       = 0.0005          # taker per side
TRAIN_FRAC = 0.70
ANN       = math.sqrt(365)  # daily → annualized Sharpe
N = NormalDist()


# ── indicators ──────────────────────────────────────────────────────────────
def rsi(c, n=14):
    d = c.diff()
    up = d.clip(lower=0).rolling(n).mean()
    dn = (-d.clip(upper=0)).rolling(n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def macd(c, f=12, s=26, sig=9):
    m = c.ewm(span=f).mean() - c.ewm(span=s).mean()
    return m, m.ewm(span=sig).mean()


# ── strategy zoo: each returns a position series (1 long / 0 flat / -1 short) ──
def build_strategies():
    S = []
    def add(name, fn): S.append((name, fn))
    for f, s in [(10, 30), (20, 50), (50, 200)]:
        add(f"SMAx({f},{s})", lambda c, f=f, s=s: (c.rolling(f).mean() > c.rolling(s).mean()).astype(float))
        add(f"SMAx±({f},{s})", lambda c, f=f, s=s: np.sign(c.rolling(f).mean() - c.rolling(s).mean()))
    for f, s in [(12, 26), (9, 21)]:
        add(f"EMAx({f},{s})", lambda c, f=f, s=s: (c.ewm(span=f).mean() > c.ewm(span=s).mean()).astype(float))
        add(f"EMAx±({f},{s})", lambda c, f=f, s=s: np.sign(c.ewm(span=f).mean() - c.ewm(span=s).mean()))
    for lo, hi in [(30, 70), (20, 80), (25, 75)]:
        add(f"RSIrev({lo},{hi})", lambda c, lo=lo, hi=hi: pd.Series(
            np.where(rsi(c) < lo, 1.0, np.where(rsi(c) > hi, -1.0, np.nan)), index=c.index).ffill().fillna(0))
    add("MACD", lambda c: (macd(c)[0] > macd(c)[1]).astype(float))
    add("MACD±", lambda c: np.sign(macd(c)[0] - macd(c)[1]))
    for n, k in [(20, 2.0), (20, 2.5), (50, 2.0)]:
        def bb(c, n=n, k=k):
            m, sd = c.rolling(n).mean(), c.rolling(n).std()
            return pd.Series(np.where(c < m - k * sd, 1.0, np.where(c > m + k * sd, -1.0, np.nan)),
                             index=c.index).ffill().fillna(0)
        add(f"BBrev({n},{k})", bb)
    for n in [20, 55, 100]:
        add(f"Donchian({n})", lambda c, n=n: (c >= c.rolling(n).max()).astype(float).replace(0, np.nan).ffill().fillna(0))
    for n in [10, 30, 90]:
        add(f"Mom({n})", lambda c, n=n: (c.pct_change(n) > 0).astype(float))
        add(f"Mom±({n})", lambda c, n=n: np.sign(c.pct_change(n)))
    for n, z in [(20, 1.5), (20, 2.0), (50, 2.0)]:
        def zr(c, n=n, z=z):
            zz = (c - c.rolling(n).mean()) / c.rolling(n).std()
            return pd.Series(np.where(zz < -z, 1.0, np.where(zz > z, -1.0, np.nan)),
                             index=c.index).ffill().fillna(0)
        add(f"Zrev({n},{z})", zr)
    return S


def sharpe(returns):
    r = returns.dropna()
    if len(r) < 10 or r.std() == 0:
        return 0.0
    return r.mean() / r.std() * ANN


def backtest(close, pos):
    pos = pd.Series(pos, index=close.index).fillna(0)
    ret = pos.shift(1) * close.pct_change() - FEE * pos.diff().abs()
    return ret


def deflated_sr0(sr_list):
    if len(sr_list) < 2:
        return 0.0
    V = st.variance(sr_list)
    n = len(sr_list)
    g = 0.5772156649
    return math.sqrt(V) * ((1 - g) * N.inv_cdf(1 - 1.0 / n) + g * N.inv_cdf(1 - 1.0 / (n * math.e)))


def psr(sr, sr0, r):
    r = r.dropna()
    n = len(r)
    if n < 10 or r.std() == 0:
        return 0.0
    z = (r - r.mean()) / r.std()
    sk = (z ** 3).mean()
    ku = (z ** 4).mean()
    sr_d = sr / ANN                         # de-annualize for the per-bar PSR
    denom = math.sqrt(max(1e-9, 1 - sk * sr_d + ((ku - 1) / 4) * sr_d * sr_d))
    return N.cdf((sr_d - sr0 / ANN) * math.sqrt(n - 1) / denom)


def main():
    b = ccxt.binance()
    data = {}
    for a in ASSETS:
        try:
            o = b.fetch_ohlcv(a, TF, limit=BARS)
        except Exception:
            continue
        data[a] = pd.DataFrame(o, columns=["t", "o", "h", "l", "c", "v"])["c"]
    if not data:
        print("=== strategy_zoo: no data fetched (network unavailable) — skipping run ===")
        return
    strats = build_strategies()

    rows = []
    for a in data:
        close = data[a]
        split = int(len(close) * TRAIN_FRAC)
        for name, fn in strats:
            pos = fn(close)
            ret = backtest(close, pos)
            tr_sh = sharpe(ret.iloc[:split])
            te_sh = sharpe(ret.iloc[split:])
            net = (1 + ret.fillna(0)).prod() - 1
            rows.append({"strat": f"{name}@{a.split('/')[0]}", "is": tr_sh, "oos": te_sh,
                         "net": net, "ret": ret})

    df = pd.DataFrame(rows).sort_values("is", ascending=False).reset_index(drop=True)
    Nn = len(df)
    sr0 = deflated_sr0([r for r in df["is"] if not math.isnan(r)])
    print(f"=== strategy_zoo: {Nn} strategies, {ASSETS}, {BARS} daily bars, fee {FEE*100:.2f}%/side ===")
    print(f"train/test split {int(TRAIN_FRAC*100)}/{int((1-TRAIN_FRAC)*100)}  |  deflated benchmark Sharpe (N={Nn}): {sr0:.2f}\n")

    print("TOP 10 BY IN-SAMPLE Sharpe — and what they did OUT-OF-SAMPLE:")
    print(f"  {'strategy':22s} {'IS-Sharpe':>10s} {'OOS-Sharpe':>11s} {'OOS-survived?':>14s}")
    top = df.head(10)
    for _, r in top.iterrows():
        surv = "✅ yes" if r["oos"] > 0 else "❌ NO"
        print(f"  {r['strat']:22s} {r['is']:>10.2f} {r['oos']:>11.2f} {surv:>14s}")

    held = (top["oos"] > 0).sum()
    best = df.iloc[0]
    best_dsr = psr(best["is"], sr0, best["ret"].iloc[:int(len(best['ret'])*TRAIN_FRAC)])
    # the honest champion: best by OUT-OF-SAMPLE, among those positive in-sample too
    cand = df[df["is"] > 0].sort_values("oos", ascending=False)
    champ = cand.iloc[0] if len(cand) else None

    print(f"\nHONEST READ:")
    print(f"  • top-10 in-sample winners that stayed positive OOS: {held}/10")
    print(f"  • best in-sample ({best['strat']}, IS Sharpe {best['is']:.2f}) → OOS Sharpe {best['oos']:.2f}, "
          f"DSR {best_dsr:.2f} ({'clears' if best_dsr>0.95 else 'FAILS'} the N={Nn} deflation)")
    if champ is not None:
        print(f"  • best OOS survivor: {champ['strat']}  IS {champ['is']:.2f} / OOS {champ['oos']:.2f}")
    pos_oos = (df["oos"] > 0).mean() * 100
    print(f"  • across ALL {Nn}: {pos_oos:.0f}% positive OOS (≈50% = coinflip = no edge)")
    verdict = ("DATA-MINING NULL — in-sample winners don't survive OOS / DSR; calibrated markets."
               if best_dsr <= 0.95 or held < 6 else
               "POSSIBLE survivor — needs walk-forward confirmation before any belief.")
    print(f"\n  VERDICT (single split): {verdict}")

    # ── WALK-FORWARD: the honest "follow this process" test ──────────────────
    # Roll windows; at each, pick the best strategy by trailing-train Sharpe and trade it
    # the next window. Concatenate those realized returns = what a real selector earns.
    series = [(r["strat"], r["ret"].fillna(0).reset_index(drop=True)) for _, r in df.iterrows()]
    L = len(series[0][1])
    TRAIN, TEST = 365, 90
    wf_ret, picks, pos_windows, n_windows = [], [], 0, 0
    i = TRAIN
    while i + TEST <= L:
        best_lab, best_sh = None, -1e9
        for lab, ret in series:
            tr = ret.iloc[i - TRAIN:i]
            sh = tr.mean() / tr.std() * ANN if tr.std() > 0 else -1e9
            if sh > best_sh:
                best_sh, best_lab = sh, lab
        chosen = dict(series)[best_lab].iloc[i:i + TEST]
        wf_ret.extend(chosen.tolist())
        picks.append(best_lab)
        n_windows += 1
        if chosen.sum() > 0:
            pos_windows += 1
        i += TEST
    wf = pd.Series(wf_ret)
    wf_sh = wf.mean() / wf.std() * ANN if len(wf) > 2 and wf.std() > 0 else 0.0
    wf_total = (1 + wf).prod() - 1
    print(f"\n  WALK-FORWARD (train {TRAIN}d → trade next {TEST}d, roll; pick best-of-{Nn} each window):")
    print(f"    {n_windows} windows · profitable windows {pos_windows}/{n_windows} · "
          f"WF Sharpe {wf_sh:+.2f} · WF total {wf_total*100:+.1f}%")
    print(f"    picks each window: {', '.join(picks)}")
    print(f"    VERDICT (walk-forward): "
          + ("NULL — selecting the trailing winner does not earn out-of-sample (the honest truth)."
             if wf_sh < 0.5 or pos_windows <= n_windows / 2 else
             "survives walk-forward — rare; verify with more data before belief."))


if __name__ == "__main__":
    main()
