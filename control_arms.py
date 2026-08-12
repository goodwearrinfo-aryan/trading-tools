#!/usr/bin/env python3
"""control_arms — random-entry CONTROL twins for the trading bots.  Paper, keyless, $0.

The gate checks "beats control" but there was no control, so that gate was dead. Each twin
trades the SAME universe / notional / cost as its real bot, but with RANDOM entry
selection+side and a comparable random hold, marking REAL market P&L. The logic:

  if a real bot can't beat its random twin, its "edge" is just the structural drift ANY
  position in that space captures — not entry skill. Controls MUST lose for the edge to be
  real. This is the live-bot form of the discipline strategy_zoo proved (paper winners are
  mirages without a baseline).

Three twins: funding (random symbol/side carry, real funding accrual), pairs (random pair/
side, spread return), vol (random side, IV−RV). Random hold per position. Read-only to the
real books; writes only *_control.json. Run every 5 min like the scanners.
"""
import json, random, math
from pathlib import Path
import edgelib as E

NOTIONAL, FEE = 100.0, 0.0005
P_OPEN = 0.5                       # per-scan chance to open a new control position
CAP = 12

FUND_UNIV = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "SUI",
             "TON", "TRX", "LTC", "DOT", "NEAR", "UNI", "ATOM", "FIL", "BCH", "XLM"]
PAIR_UNIV = [("ETH", "BTC"), ("SOL", "ETH"), ("BNB", "BTC"), ("LTC", "BTC"),
             ("AVAX", "SOL"), ("LINK", "ETH"), ("ADA", "BNB"), ("DOT", "ETH")]


def perp(x): return f"{x}/USDT:USDT"
def spot(x): return f"{x}/USDT"


# ── funding control ──────────────────────────────────────────────────────────
def funding_control():
    STATE = E.BASE / "funding_control.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0})
    s["scans"] += 1
    try:
        bp, bs = E.binance_perp(), E.binance_spot()
        frs, pts, sts = bp.fetch_funding_rates(), bp.fetch_tickers(), bs.fetch_tickers()
    except Exception as e:
        # LOUD, not silent: a swallowed fetch here is what produced 155 scans of nothing
        # while the workflow reported success. Record it so status/monitor can SEE it.
        s["last_error"] = f"{E.now_iso()} feed: {type(e).__name__}: {str(e)[:160]}"
        s["feed_fail_scans"] = s.get("feed_fail_scans", 0) + 1
        E.save_state(STATE, s); return s
    s.pop("last_error", None)
    def q(x):
        fr = (frs.get(perp(x)) or {}).get("fundingRate")
        pp = (pts.get(perp(x)) or {}).get("last")
        sp = (sts.get(spot(x)) or {}).get("last")
        return (fr, pp, sp) if (fr is not None and pp and sp) else None
    # exits (random hold elapsed)
    for k in list(s["positions"]):
        pos = s["positions"][k]; r = q(pos["x"])
        if r is None: continue
        fr, pp, sp = r
        elapsed_h = (E.now_ts() - pos["last_ts"]) / 3600.0
        pos["funding"] += pos["sign"] * fr * NOTIONAL * (elapsed_h / 8.0)
        pos["last_ts"] = E.now_ts()
        if (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            basis = NOTIONAL * ((sp / pos["sp0"] - 1) - (pp / pos["pp0"] - 1))
            pnl = pos["funding"] + basis - 4 * FEE * NOTIONAL
            s["equity"] += pnl
            s["closed"].append({"pnl": round(pnl, 4), "x": pos["x"], "ts": E.now_iso()})
            del s["positions"][k]
    # random entry
    if len(s["positions"]) < CAP and random.random() < P_OPEN:
        x = random.choice(FUND_UNIV); r = q(x)
        if r and x not in {p["x"] for p in s["positions"].values()}:
            fr, pp, sp = r
            s["positions"][f"c{s['scans']}_{x}"] = {
                "x": x, "sign": random.choice([1, -1]), "pp0": pp, "sp0": sp,
                "funding": 0.0, "t0": E.now_ts(), "last_ts": E.now_ts(),
                "hold_h": random.uniform(24, 96)}
    E.save_state(STATE, s); return s


# ── pairs control ────────────────────────────────────────────────────────────
def pairs_control():
    STATE = E.BASE / "pairs_control.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0})
    s["scans"] += 1
    syms = sorted({perp(a) for a, b in PAIR_UNIV} | {perp(b) for a, b in PAIR_UNIV})
    try:
        ts = E.binance_perp().fetch_tickers(syms)
    except Exception as e:
        s["last_error"] = f"{E.now_iso()} feed: {type(e).__name__}: {str(e)[:160]}"
        s["feed_fail_scans"] = s.get("feed_fail_scans", 0) + 1
        E.save_state(STATE, s); return s
    s.pop("last_error", None)
    px = lambda x: (ts.get(perp(x)) or {}).get("last")
    for k in list(s["positions"]):
        pos = s["positions"][k]; a, b = pos["a"], pos["b"]
        pa, pb = px(a), px(b)
        if not pa or not pb: continue
        if (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            mark = pos["sa"] * (pa / pos["pa0"] - 1) + pos["sb"] * (pb / pos["pb0"] - 1)
            pnl = mark * NOTIONAL - 4 * FEE * NOTIONAL
            s["equity"] += pnl
            s["closed"].append({"pnl": round(pnl, 4), "pair": f"{a}~{b}", "ts": E.now_iso()})
            del s["positions"][k]
    if len(s["positions"]) < CAP and random.random() < P_OPEN:
        a, b = random.choice(PAIR_UNIV); pa, pb = px(a), px(b)
        if pa and pb:
            sa = random.choice([1, -1])
            s["positions"][f"c{s['scans']}_{a}{b}"] = {
                "a": a, "b": b, "sa": sa, "sb": -sa, "pa0": pa, "pb0": pb,
                "t0": E.now_ts(), "hold_h": random.uniform(24, 120)}
    E.save_state(STATE, s); return s


# ── vol control ──────────────────────────────────────────────────────────────
def vol_control():
    STATE = E.BASE / "vol_control.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0})
    s["scans"] += 1
    VEGA = 10.0
    def iv_rv(ccy):
        try:
            d = E.exch("deribit"); end = int(E.now_ts() * 1000)
            r = d.public_get_get_volatility_index_data({"currency": ccy, "start_timestamp": end - 3*3600*1000,
                "end_timestamp": end, "resolution": "3600"})
            iv = float(r["result"]["data"][-1][4])
            o = E.binance_perp().fetch_ohlcv(f"{ccy}/USDT:USDT", "1h", limit=169)
            rv = E.realized_vol([c[4] for c in o], 24*365) * 100
            return iv, rv
        except Exception:
            return None
    for k in list(s["positions"]):
        pos = s["positions"][k]; r = iv_rv(pos["ccy"])
        if r is None: continue
        iv, rv = r
        if (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            mark = pos["sign"] * VEGA * (pos["iv0"] - rv)   # sign=+1 short vol
            s["equity"] += mark
            s["closed"].append({"pnl": round(mark, 4), "ccy": pos["ccy"], "ts": E.now_iso()})
            del s["positions"][k]
    if len(s["positions"]) < 4 and random.random() < P_OPEN:
        ccy = random.choice(["BTC", "ETH"]); r = iv_rv(ccy)
        if r and ccy not in {p["ccy"] for p in s["positions"].values()}:
            iv, rv = r
            s["positions"][f"c{s['scans']}_{ccy}"] = {
                "ccy": ccy, "sign": random.choice([1, -1]), "iv0": iv,
                "t0": E.now_ts(), "hold_h": random.uniform(48, 168)}
    E.save_state(STATE, s); return s


# ── xfund control (random venue pair/assignment) ─────────────────────────────
def xfund_control():
    STATE = E.BASE / "xfund_control.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0})
    s["scans"] += 1
    vfee = {"binance": 0.0005, "bybit": 0.0006, "okx": 0.0005}
    ex = {v: E.exch(v) for v in vfee}
    ex["binance"] = E.binance_perp()
    def fund(v, x):
        try:
            return ex[v].fetch_funding_rate(perp(x))["fundingRate"]
        except Exception:
            return None
    for k in list(s["positions"]):
        pos = s["positions"][k]
        fa, fb = fund(pos["a"], pos["x"]), fund(pos["b"], pos["x"])
        if fa is None or fb is None:
            continue
        elapsed_h = (E.now_ts() - pos["last_ts"]) / 3600.0
        pos["collected"] += (fa - fb) * NOTIONAL * (elapsed_h / 8.0)   # random side → signed
        pos["last_ts"] = E.now_ts()
        if (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            pnl = pos["collected"] - (vfee[pos["a"]] + vfee[pos["b"]]) * 2 * NOTIONAL
            s["equity"] += pnl
            s["closed"].append({"pnl": round(pnl, 4), "x": pos["x"], "ts": E.now_iso()})
            del s["positions"][k]
    if len(s["positions"]) < CAP and random.random() < P_OPEN:
        x = random.choice(FUND_UNIV); a, b = random.sample(list(vfee), 2)   # random venue pair
        if fund(a, x) is not None and fund(b, x) is not None and x not in {p["x"] for p in s["positions"].values()}:
            s["positions"][f"c{s['scans']}_{x}"] = {"x": x, "a": a, "b": b, "collected": 0.0,
                "t0": E.now_ts(), "last_ts": E.now_ts(), "hold_h": random.uniform(24, 168)}
    E.save_state(STATE, s); return s


def run():
    out = []
    for name, fn in [("funding", funding_control), ("pairs", pairs_control),
                     ("vol", vol_control), ("xfund", xfund_control)]:
        try:
            s = fn()
            n = len(s["closed"])
            out.append(f"{name} ctrl: eq ${s['equity']:.2f} pnl {s['equity']-1000:+.2f} closed {n} open {len(s['positions'])}")
        except Exception as e:
            out.append(f"{name} ctrl: ERROR {type(e).__name__}")
    E.log("control", " | ".join(out))


if __name__ == "__main__":
    run()
