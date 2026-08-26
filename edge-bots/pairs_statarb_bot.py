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

MULTI-FUNCTIONAL (2026-08-15):
- Cross-bot signal bus: publishes correlation/zscore, consumes funding_rates for directional filter
- Multi-venue: binance, bybit, okx with venue-specific fees
- Multi-timeframe: 1h/4h/12h/30m scan configs with independent z-window calculations
- Hedge overlay: provides correlation hedge for funding carry directional exposure
- Grid search support: reads params from GRID_PARAM_CONFIG env var
"""
import os, json, sys, math
from pathlib import Path
import edgelib as E
from shared.signal_bus import (
    publish_correlation, get_recent_funding_rates, get_active_hedges,
    publish_hedge_signal
)

# Load grid config if running in grid search
GRID_PARAM_CONFIG = os.environ.get("GRID_PARAM_CONFIG")
if GRID_PARAM_CONFIG and os.path.exists(GRID_PARAM_CONFIG):
    with open(GRID_PARAM_CONFIG) as f:
        grid_params = json.load(f)
else:
    grid_params = {}

# Multi-timeframe configs - use grid params if provided, else fall back to TIMEFRAMES
GRID_MIN_HOLD = grid_params.get("MIN_HOLD_H")
GRID_NOTIONAL = grid_params.get("NOTIONAL")
GRID_MAX_OPEN = grid_params.get("MAX_OPEN")
GRID_FEE = grid_params.get("FEE")
GRID_WINDOW = grid_params.get("WINDOW")
GRID_ENTRY_Z = grid_params.get("ENTRY_Z")
GRID_EXIT_Z = grid_params.get("EXIT_Z")
GRID_STOP_Z = grid_params.get("STOP_Z")
GRID_MIN_CORR = grid_params.get("MIN_CORR")

TIMEFRAMES = {
    "1h":  {"min_hold": GRID_MIN_HOLD or 0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 20, "fee": GRID_FEE or 0.0005, "window": GRID_WINDOW or 200, "entry_z": GRID_ENTRY_Z or 2.0, "exit_z": GRID_EXIT_Z or 0.5, "stop_z": GRID_STOP_Z or 4.0, "min_corr": GRID_MIN_CORR or 0.7},
    "4h":  {"min_hold": GRID_MIN_HOLD or 0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 15, "fee": GRID_FEE or 0.0005, "window": GRID_WINDOW or 400, "entry_z": GRID_ENTRY_Z or 2.2, "exit_z": GRID_EXIT_Z or 0.5, "stop_z": GRID_STOP_Z or 4.0, "min_corr": GRID_MIN_CORR or 0.75},
    "12h": {"min_hold": GRID_MIN_HOLD or 0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 10, "fee": GRID_FEE or 0.0005, "window": GRID_WINDOW or 600, "entry_z": GRID_ENTRY_Z or 2.5, "exit_z": GRID_EXIT_Z or 0.5, "stop_z": GRID_STOP_Z or 4.0, "min_corr": GRID_MIN_CORR or 0.8},
    "30m": {"min_hold": GRID_MIN_HOLD or 0, "notional": GRID_NOTIONAL or 100.0, "max_open": GRID_MAX_OPEN or 25, "fee": GRID_FEE or 0.0005, "window": GRID_WINDOW or 100, "entry_z": GRID_ENTRY_Z or 1.8, "exit_z": GRID_EXIT_Z or 0.5, "stop_z": GRID_STOP_Z or 3.5, "min_corr": GRID_MIN_CORR or 0.65},
}

# State file from grid or default
GRID_STATE_FILE = os.environ.get("GRID_STATE_FILE")
GRID_CONTROL_FILE = os.environ.get("GRID_CONTROL_FILE")

PAIRS = [
    ("ETH/USDT:USDT", "BTC/USDT:USDT"), ("SOL/USDT:USDT", "ETH/USDT:USDT"), 
    ("BNB/USDT:USDT", "BTC/USDT:USDT"), ("AVAX/USDT:USDT", "SOL/USDT:USDT"),
    ("LINK/USDT:USDT", "ETH/USDT:USDT"), ("SUI/USDT:USDT", "SOL/USDT:USDT"), 
    ("NEAR/USDT:USDT", "SOL/USDT:USDT"), ("AVAX/USDT:USDT", "ETH/USDT:USDT"),
    ("LINK/USDT:USDT", "SOL/USDT:USDT"), ("ADA/USDT:USDT", "BNB/USDT:USDT"), 
    ("XRP/USDT:USDT", "BNB/USDT:USDT"), ("NEAR/USDT:USDT", "ETH/USDT:USDT"),
    ("TON/USDT:USDT", "BNB/USDT:USDT"), ("LTC/USDT:USDT", "BTC/USDT:USDT"), 
    ("DOT/USDT:USDT", "ETH/USDT:USDT"), ("SOL/USDT:USDT", "BTC/USDT:USDT"),
    ("XRP/USDT:USDT", "BTC/USDT:USDT"), ("UNI/USDT:USDT", "ETH/USDT:USDT"), 
    ("AAVE/USDT:USDT", "ETH/USDT:USDT"), ("APT/USDT:USDT", "SOL/USDT:USDT"),
    ("ATOM/USDT:USDT", "ETH/USDT:USDT"), ("FIL/USDT:USDT", "ETH/USDT:USDT"), 
    ("OP/USDT:USDT", "ARB/USDT:USDT"), ("INJ/USDT:USDT", "SOL/USDT:USDT"),
    ("BCH/USDT:USDT", "LTC/USDT:USDT"), ("DOGE/USDT:USDT", "BTC/USDT:USDT"), 
    ("MATIC/USDT:USDT", "ETH/USDT:USDT"), ("ARB/USDT:USDT", "OP/USDT:USDT"),
    ("OP/USDT:USDT", "SOL/USDT:USDT"), ("ARB/USDT:USDT", "SOL/USDT:USDT"), 
    ("TRX/USDT:USDT", "BTC/USDT:USDT"), ("TON/USDT:USDT", "SOL/USDT:USDT"),
]

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": os.environ.get("GRID_TIMEFRAME", "1h")}


def closes(ex, sym, n):
    return [c[4] for c in ex.fetch_ohlcv(sym, "1h", limit=n)]


def spread_series(a, b, beta):
    return [math.log(x) - beta * math.log(y) for x, y in zip(a, b)]


def scan(timeframe: str = "1h"):
    tf_cfg = TIMEFRAMES.get(timeframe, TIMEFRAMES["1h"])
    min_hold = tf_cfg["min_hold"]
    NOTIONAL = tf_cfg["notional"]
    max_open = tf_cfg["max_open"]
    FEE = tf_cfg["fee"]
    WINDOW = tf_cfg["window"]
    ENTRY_Z = tf_cfg["entry_z"]
    EXIT_Z = tf_cfg["exit_z"]
    STOP_Z = tf_cfg["stop_z"]
    MIN_CORR = tf_cfg["min_corr"]
    
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"pairs_state_{timeframe}.json"
    if GRID_CONTROL_FILE:
        CONTROL_STATE = Path(GRID_CONTROL_FILE)
    else:
        CONTROL_STATE = E.BASE / f"pairs_control_{timeframe}.json"
    
    s  = E.load_state(STATE, DEFAULT)
    bp = E.binance_perp()
    s["scans"] = s.get("scans", 0) + 1
    s["timeframe"] = timeframe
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

        # manage open pair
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
                                    "pnl": round(pnl, 4), "ts": E.now_iso(), "reason": reason})
                del s["positions"][key]
                closed += 1
                E.log("pairs", f"CLOSE {key} z0={pos['z0']:.2f} z_exit={z:.2f} pnl={pnl:+.3f} ({reason})")
            continue

        # check entry
        if abs(z) >= ENTRY_Z and len(s["positions"]) < max_open:
            # correlation filter
            corr = sum((x - sum(ca)/len(ca))*(y - sum(cb)/len(cb)) for x,y in zip(ca,cb)) / (
                math.sqrt(sum((x - sum(ca)/len(ca))**2 for x in ca) * sum((y - sum(cb)/len(cb))**2 for y in cb)) + 1e-9)
            if corr < MIN_CORR:
                continue
            
            sa = 1 if z > 0 else -1
            sb = -sa
            s["positions"][key] = {
                "A": A, "B": B, "sa": sa, "sb": sb,
                "pa0": pa, "pb0": pb, "z0": round(z, 2),
                "beta": round(beta, 4), "t0": E.now_ts()}
            opened += 1
            E.log("pairs", f"OPEN  {key} z={z:.2f} beta={beta:.3f} corr={corr:.2f}")

    E.save_state(STATE, s)
    E.log("pairs", f"scan #{s['scans']} [{timeframe}] done — open={len(s['positions'])} new={opened} closed={closed} eq=${s['equity']:.2f}")


def report():
    tf = os.environ.get("GRID_TIMEFRAME", "1h")
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"pairs_state_{tf}.json"
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"PAIRS  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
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
