#!/usr/bin/env python3
"""Stat-arb pairs — paper, keyless, $0.  NON-PREDICTIVE (market-neutral).

Mechanism: two correlated assets share a mean-reverting spread = log(A) − β·log(B).
When the spread's z-score is extreme, fade it dollar-neutral: z>+2 → short A / long B,
z<−2 → long A / short B. Close on reversion to the mean (|z|<0.5).

HONEST TRAP: cointegration is not permanent — it breaks in regime shifts, and a "cheap"
spread can keep widening (the pair de-couples). Two guards: a hard |z|>4 divergence stop
(cut a broken pair, don't average down) and the explicit caveat that β and z here are
computed IN-SAMPLE on the trailing window — a real graduation needs a walk-forward /
out-of-sample gate before any size. Paper P&L is a hypothesis, not a verdict.
"""
import edgelib as E

STATE    = E.BASE / "pairs_state.json"
def _p(a, b):
    return (f"{a}/USDT:USDT", f"{b}/USDT:USDT")
PAIRS    = [_p("ETH", "BTC"), _p("SOL", "ETH"), _p("BNB", "BTC"), _p("AVAX", "SOL"),
            _p("LINK", "ETH"), _p("SUI", "SOL"), _p("NEAR", "SOL"), _p("AVAX", "ETH"),
            _p("LINK", "SOL"), _p("ADA", "BNB"), _p("XRP", "BNB"), _p("NEAR", "ETH"),
            _p("TON", "BNB"), _p("LTC", "BTC"), _p("DOT", "ETH"), _p("SOL", "BTC"),
            _p("XRP", "BTC"), _p("UNI", "ETH"), _p("AAVE", "ETH"), _p("APT", "SOL"),
            _p("ATOM", "ETH"), _p("FIL", "ETH"), _p("OP", "ARB"), _p("INJ", "SOL"),
            _p("BCH", "LTC")]   # correlated / same-sector pairs
WINDOW   = 240        # hourly bars for β + z
ENTER_Z  = 2.0
EXIT_Z   = 0.5
STOP_Z   = 4.0        # cointegration-break stop
NOTIONAL = 100.0      # per leg
FEE      = E.FEES["binance"]

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0}


def closes(ex, sym, n):
    return [c[4] for c in ex.fetch_ohlcv(sym, "1h", limit=n)]


def spread_series(a, b, beta):
    import math
    return [math.log(x) - beta * math.log(y) for x, y in zip(a, b)]


def scan():
    s  = E.load_state(STATE, DEFAULT)
    bp = E.binance_perp()
    s["scans"] = s.get("scans", 0) + 1
    opened = closed = 0

    for A, B in PAIRS:
        key = f"{A.split('/')[0]}~{B.split('/')[0]}"
        try:
            ca = closes(bp, A, WINDOW)
            cb = closes(bp, B, WINDOW)
        except Exception as e:
            E.log("pairs", f"skip {key}: {type(e).__name__}")
            continue
        n = min(len(ca), len(cb))
        if n < WINDOW // 2:
            continue
        ca, cb = ca[-n:], cb[-n:]
        beta = E.hedge_ratio(ca, cb)
        spr  = spread_series(ca, cb, beta)
        z    = E.rolling_z(spr)
        pa, pb = ca[-1], cb[-1]

        # ── manage open pair ────────────────────────────────────────────────
        if key in s["positions"]:
            pos = s["positions"][key]
            mark = (pos["sa"] * (pa / pos["pa0"] - 1) +
                    pos["sb"] * (pb / pos["pb0"] - 1)) * NOTIONAL
            if abs(z) < EXIT_Z or abs(z) > STOP_Z:
                reason = "revert" if abs(z) < EXIT_Z else "break"
                fees = 4 * FEE * NOTIONAL
                pnl  = mark - fees
                s["equity"] += pnl
                s["closed"].append({"pair": key, "z0": round(pos["z0"], 2), "z_exit": round(z, 2),
                                    "pnl": round(pnl, 4), "reason": reason,
                                    "held_h": round((E.now_ts()-pos["t0"])/3600, 1), "ts": E.now_iso()})
                del s["positions"][key]
                closed += 1
                E.log("pairs", f"CLOSE {key} [{reason}] z {pos['z0']:+.2f}->{z:+.2f} "
                               f"pnl={pnl:+.3f} eq={s['equity']:.2f}")
            continue

        # ── enter on an extreme spread ──────────────────────────────────────
        if abs(z) > ENTER_Z:
            sa = -1 if z > 0 else 1          # z>0: spread rich → short A, long B
            sb = -sa
            s["positions"][key] = {"sa": sa, "sb": sb, "pa0": pa, "pb0": pb, "beta": round(beta, 4),
                                   "z0": z, "t0": E.now_ts()}
            opened += 1
            E.log("pairs", f"OPEN  {key} z={z:+.2f} β={beta:.3f} "
                           f"({'short' if sa<0 else 'long'} {A.split('/')[0]})")
        else:
            E.log("pairs", f"{key} z={z:+.2f} β={beta:.3f} — inside band")

    E.save_state(STATE, s)
    E.log("pairs", f"scan #{s['scans']} done — open={len(s['positions'])} new={opened} "
                   f"closed={closed} eq=${s['equity']:.2f}")


def report():
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"PAIRS-STATARB  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}")
    if c:
        breaks = sum(1 for t in c if t["reason"] == "break")
        wins = sum(1 for t in c if t["pnl"] > 0)
        print(f"  win-rate {100*wins/len(c):.0f}%  cointegration-breaks {breaks}")


if __name__ == "__main__":
    import sys
    report() if "--report" in sys.argv else scan()
