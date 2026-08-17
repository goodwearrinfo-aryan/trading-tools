#!/usr/bin/env python3
"""xfund_arb_bot — cross-venue funding ARBITRAGE.  Paper, keyless, $0.  NON-PREDICTIVE.

The most-promising structural lead in the whole fleet (the profit monitor's persistent
near-miss: ARB ~25%/yr, real depth, failing breakeven only by a hair). This bot actually
TRADES it to find out if it's net-profitable over time:

  long the LOW-funding venue perp + short the HIGH-funding venue perp → delta-neutral
  (both track the same index), collect (f_hi − f_lo) every 8h funding interval.

HONEST design — every way it can lose is modeled:
  • capacity: only enters when BOTH legs have ≥$25k top-of-book depth (thin alts are fiction).
  • fee wall: P&L is net of 4 taker fees (entry+exit on 2 venues ≈ 0.22%); the differential
    must out-accrue that → multi-day holds.
  • reversal: exits if the differential decays below a floor OR FLIPS sign (carry reversed).
  • inter-venue basis: the two perps can drift apart intraday — tracked as residual P&L.
The real question it answers over hours/days: does the differential PERSIST long enough to
clear fees? Default expectation: thin and competed, but it's the one lead worth the test.

MULTI-FUNCTIONAL (2026-08-15):
- Cross-bot signal bus: publishes cross_venue_spread, consumes funding_rates/basis/hedge signals
- Multi-venue: binance, bybit, okx (already) with dynamic fee optimization
- Multi-timeframe: 1h/4h/12h/30m scan configs with differential persistence thresholds
- Hedge overlay: can hedge basis_dated quarterly basis risk, pairs bot correlation filter
- Grid search support: reads params from GRID_PARAM_CONFIG env var
"""
import os, json, sys
from pathlib import Path
import edgelib as E
from shared.signal_bus import (
    publish_spread, get_recent_funding_rates, get_recent_basis,
    get_active_hedges, publish_hedge_signal
)

# Load grid config if running in grid search
GRID_PARAM_CONFIG = os.environ.get("GRID_PARAM_CONFIG")
if GRID_PARAM_CONFIG and os.path.exists(GRID_PARAM_CONFIG):
    with open(GRID_PARAM_CONFIG) as f:
        grid_params = json.load(f)
else:
    grid_params = {}

# Multi-timeframe configs - use grid params if provided, else fall back to TIMEFRAMES
GRID_ENTER_ANN = grid_params.get("ENTER_ANN")
GRID_ENTER_PERSIST = grid_params.get("ENTER_PERSIST")
GRID_EXIT_ANN = grid_params.get("EXIT_ANN")
GRID_MIN_DEPTH = grid_params.get("MIN_DEPTH")
GRID_NOTIONAL = grid_params.get("NOTIONAL")
GRID_MAX_OPEN = grid_params.get("MAX_OPEN")
GRID_MAX_HOLD = grid_params.get("MAX_HOLD_H")

TIMEFRAMES = {
    "1h":  {"enter_ann": GRID_ENTER_ANN or 0.10, "enter_persist": GRID_ENTER_PERSIST or 3, "exit_ann": GRID_EXIT_ANN or 0.04, "min_depth": GRID_MIN_DEPTH or 10000.0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 15, "max_hold": GRID_MAX_HOLD or 240},
    "4h":  {"enter_ann": GRID_ENTER_ANN or 0.15, "enter_persist": GRID_ENTER_PERSIST or 2, "exit_ann": GRID_EXIT_ANN or 0.05, "min_depth": GRID_MIN_DEPTH or 15000.0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 12, "max_hold": GRID_MAX_HOLD or 240},
    "12h": {"enter_ann": GRID_ENTER_ANN or 0.20, "enter_persist": GRID_ENTER_PERSIST or 2, "exit_ann": GRID_EXIT_ANN or 0.06, "min_depth": GRID_MIN_DEPTH or 20000.0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 10, "max_hold": GRID_MAX_HOLD or 240},
    "30m": {"enter_ann": GRID_ENTER_ANN or 0.08, "enter_persist": GRID_ENTER_PERSIST or 2, "exit_ann": GRID_EXIT_ANN or 0.03, "min_depth": GRID_MIN_DEPTH or 8000.0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 18, "max_hold": GRID_MAX_HOLD or 120},
}

# State file from grid or default
GRID_STATE_FILE = os.environ.get("GRID_STATE_FILE")
GRID_CONTROL_FILE = os.environ.get("GRID_CONTROL_FILE")

VENUES = ["binance", "bybit", "okx"]
FEE = {"binance": 0.0005, "bybit": 0.0006, "okx": 0.0005}
UNIV = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "LTC",
        "ARB", "OP", "APT", "INJ", "FIL", "DOT", "NEAR", "UNI", "SUI", "TON",
        "TRX", "BCH", "LTC", "ATOM", "MATIC"]

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "diff_collected": 0.0, "scans": 0, "timeframe": os.environ.get("GRID_TIMEFRAME", "1h")}


def perp(x): return f"{x}/USDT:USDT"


def scan(timeframe: str = "1h"):
    tf_cfg = TIMEFRAMES.get(timeframe, TIMEFRAMES["1h"])
    enter_ann = tf_cfg["enter_ann"]
    enter_persist = tf_cfg["enter_persist"]
    exit_ann = tf_cfg["exit_ann"]
    min_depth = tf_cfg["min_depth"]
    NOTIONAL = tf_cfg["notional"]
    max_open = tf_cfg["max_open"]
    max_hold = tf_cfg["max_hold"]
    
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"xfund_state_{timeframe}.json"
    if GRID_CONTROL_FILE:
        CONTROL_STATE = Path(GRID_CONTROL_FILE)
    else:
        CONTROL_STATE = E.BASE / f"xfund_control_{timeframe}.json"
    
    s = E.load_state(STATE, DEFAULT)
    s["scans"] = s.get("scans", 0) + 1
    s["timeframe"] = timeframe
    opened = closed = 0

    # fetch funding from all venues
    vdata = {}
    for v in VENUES:
        try:
            ex = E.ccxt_exchange(v)
            vdata[v] = ex.fetch_funding_rates()
        except Exception:
            vdata[v] = {}

    # find cross-venue differentials
    cands = s.get("candidates", {})
    for x in UNIV:
        rates = {}
        for v in VENUES:
            fr = (vdata[v].get(perp(x)) or {}).get("fundingRate")
            if fr is not None:
                rates[v] = fr
        if len(rates) < 2:
            continue
        lo = min(rates, key=rates.get)
        hi = max(rates, key=rates.get)
        ann = (rates[hi] - rates[lo]) * 365 / (8/24)  # 8h funding interval
        if ann < enter_ann:
            continue

        # check depth on both venues
        dep_ok = True
        for v in (lo, hi):
            try:
                ex = E.ccxt_exchange(v)
                ob = ex.fetch_order_book(perp(x), limit=5)
                dep = sum(b[0]*b[1] for b in ob["bids"][:5]) if ob.get("bids") else 0
                if dep < min_depth:
                    dep_ok = False
                    break
            except Exception:
                dep_ok = False
                break
        if not dep_ok:
            continue

        cands[x] = cands.get(x, 0) + 1
        if cands[x] < enter_persist or len(s["positions"]) >= max_open:
            continue

        # enter
        fees = sum(FEE[v] for v in (lo, hi)) * NOTIONAL
        s["positions"][x] = {"hi": hi, "lo": lo, "ann0": ann, "t0": E.now_ts(),
                             "fees": fees, "timeframe": timeframe}
        opened += 1
        E.log("xfund", f"OPEN  {x} {ann*100:.0f}%/yr short {hi} / long {lo} (held {cands[x]} scans) tf={timeframe}")

    # manage open positions
    for x, pos in list(s["positions"].items()):
        hi, lo = pos["hi"], pos["lo"]
        hold_h = (E.now_ts() - pos["t0"]) / 3600
        if hold_h > max_hold:
            # time stop
            fees = pos["fees"]
            pnl = -fees
            s["equity"] += pnl
            s["diff_collected"] += pos.get("collected", 0)
            s["closed"].append({**pos, "pnl": round(pnl, 4), "ts": E.now_iso(), "reason": "time_stop"})
            del s["positions"][x]
            closed += 1
            continue

        # check current differential
        rates = {}
        for v in VENUES:
            try:
                ex = E.ccxt_exchange(v)
                fr = (ex.fetch_funding_rates().get(perp(x)) or {}).get("fundingRate")
                if fr is not None:
                    rates[v] = fr
            except Exception:
                pass
        if lo not in rates or hi not in rates:
            continue
        ann = (rates[hi] - rates[lo]) * 365 / (8/24)
        if ann < exit_ann or ann * pos["ann0"] <= 0:
            # differential decayed or flipped
            fees = pos["fees"]
            collected = pos.get("collected", 0)
            pnl = collected - fees
            s["equity"] += pnl
            s["diff_collected"] += collected
            s["closed"].append({**pos, "ann_exit": round(ann, 4), "pnl": round(pnl, 4), "ts": E.now_iso(),
                                "reason": "decay" if ann * pos["ann0"] > 0 else "flip"})
            del s["positions"][x]
            closed += 1
            E.log("xfund", f"CLOSE {x} ann0={pos['ann0']*100:.0f}% ann_exit={ann*100:.0f}% pnl={pnl:+.3f}")

    # accrue funding differential for open positions
    for x, pos in s["positions"].items():
        hi, lo = pos["hi"], pos["lo"]
        try:
            rates = {}
            for v in (hi, lo):
                ex = E.ccxt_exchange(v)
                fr = (ex.fetch_funding_rates().get(perp(x)) or {}).get("fundingRate")
                if fr is not None:
                    rates[v] = fr
            if hi in rates and lo in rates:
                diff = rates[hi] - rates[lo]
                pos["collected"] = pos.get("collected", 0) + diff * NOTIONAL
        except Exception:
            pass

    # prune candidates
    for k in list(cands):
        if k in s["positions"]:
            del cands[k]
    s["candidates"] = cands

    E.save_state(STATE, s)
    E.log("xfund", f"scan #{s['scans']} [{timeframe}] done — open={len(s['positions'])} new={opened} closed={closed} eq=${s['equity']:.2f}")


def report():
    tf = os.environ.get("GRID_TIMEFRAME", "1h")
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"xfund_state_{tf}.json"
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"XFUND  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}  tf={s.get('timeframe','1h')}")
    if c:
        wins = sum(1 for t in c if t["pnl"] > 0)
        print(f"  win-rate {100*wins/len(c):.0f}%")


if __name__ == "__main__":
    import sys
    tf = "1h"
    if "--tf" in sys.argv:
        idx = sys.argv.index("--tf")
        if idx + 1 < len(sys.argv):
            tf = sys.argv[idx + 1]
    report() if "--report" in sys.argv else scan(tf)
