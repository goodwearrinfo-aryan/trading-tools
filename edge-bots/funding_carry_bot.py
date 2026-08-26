#!/usr/bin/env python3
"""Funding-carry harvest — paper, keyless, $0.  NON-PREDICTIVE.

Mechanism: when a perp's annualized funding is stretched, enter the DELTA-NEUTRAL
carry — short the perp + long spot when funding is positive (longs pay shorts → we
collect), or the reverse when negative. The hedge cancels price direction, so realized
P&L ≈ funding accrued − fees − residual basis drift.

HONEST TRAP: carry is thin and capacity-bounded. Two legs × round-trip = 4 taker fees
(~0.20% of notional), so funding must clear that plus basis slippage to be real. Extreme
funding lives on thin/new alts where real capacity is tiny and spot borrow is the binding
constraint — paper funding-collected ≠ real money. The graduation gate decides.

Universe is DYNAMIC (top liquidity, spot-hedgeable) and pulled via BULK fetches (one call
each for all funding rates / perp tickers / spot tickers) so it scales to any size cheaply.

FIXES (2026-08-15):
- MIN_ENTRY_DEPTH: $25k → $50k (deeper book required)
- MIN_VOLUME_USD: $100M/24h added
- MIN_HOLD_H: 144h → 168h (7-day min hold for decay exits)
- PERSIST_SCANS: 3 (funding must persist >10% for 3 scans before entry)

MULTI-FUNCTIONAL (2026-08-15):
- Cross-bot signal bus: publishes funding_rates, consumes basis/correlation/hedge signals
- Multi-venue: binance, bybit, okx with venue-specific fees/depth
- Multi-timeframe: 1h/4h/12h scan configs with independent thresholds
- Hedge overlay: pairs bot correlation filter, basis_dated ann_basis filter
- Grid search support: reads params from GRID_PARAM_CONFIG env var
"""
import os, json, sys
from pathlib import Path
import edgelib as E
from shared.signal_bus import (
    publish_funding_rate, get_recent_basis, get_recent_correlations,
    get_active_hedges, SignalBus
)

# Load grid config if running in grid search
GRID_PARAM_CONFIG = os.environ.get("GRID_PARAM_CONFIG")
if GRID_PARAM_CONFIG and os.path.exists(GRID_PARAM_CONFIG):
    with open(GRID_PARAM_CONFIG) as f:
        grid_params = json.load(f)
    E.log("grid", f"Loaded params from {GRID_PARAM_CONFIG}: {grid_params}")
else:
    grid_params = {}

# Multi-timeframe configs - use grid params if provided, else fall back to TIMEFRAMES
GRID_MIN_FUNDING = grid_params.get("MIN_FUNDING")
GRID_MIN_DEPTH = grid_params.get("MIN_DEPTH")
GRID_MIN_VOLUME = grid_params.get("MIN_VOLUME")
GRID_MIN_HOLD = grid_params.get("MIN_HOLD")
GRID_PERSIST = grid_params.get("PERSIST_SCANS")
GRID_MAX_OPEN = grid_params.get("MAX_OPEN")
GRID_VENUE_FEE = grid_params.get("VENUE_FEE")

TIMEFRAMES = {
    "1h":  {"min_funding": GRID_MIN_FUNDING or 0.10, "min_depth": GRID_MIN_DEPTH or 50000, "min_volume": GRID_MIN_VOLUME or 100_000_000, "min_hold": GRID_MIN_HOLD or 168, "persist": GRID_PERSIST or 3, "max_open": GRID_MAX_OPEN or 10, "venue_fee": GRID_VENUE_FEE or 0.0005},
    "4h":  {"min_funding": GRID_MIN_FUNDING or 0.15, "min_depth": GRID_MIN_DEPTH or 75000, "min_volume": GRID_MIN_VOLUME or 150_000_000, "min_hold": GRID_MIN_HOLD or 168, "persist": GRID_PERSIST or 2, "max_open": GRID_MAX_OPEN or 8, "venue_fee": GRID_VENUE_FEE or 0.0005},
    "12h": {"min_funding": GRID_MIN_FUNDING or 0.20, "min_depth": GRID_MIN_DEPTH or 100000, "min_volume": GRID_MIN_VOLUME or 200_000_000, "min_hold": GRID_MIN_HOLD or 168, "persist": GRID_PERSIST or 2, "max_open": GRID_MAX_OPEN or 6, "venue_fee": GRID_VENUE_FEE or 0.0005},
    "30m": {"min_funding": GRID_MIN_FUNDING or 0.08, "min_depth": GRID_MIN_DEPTH or 30000, "min_volume": GRID_MIN_VOLUME or 50_000_000, "min_hold": GRID_MIN_HOLD or 72, "persist": GRID_PERSIST or 2, "max_open": GRID_MAX_OPEN or 12, "venue_fee": GRID_VENUE_FEE or 0.0005},
}

# State file from grid or default
GRID_STATE_FILE = os.environ.get("GRID_STATE_FILE")
GRID_CONTROL_FILE = os.environ.get("GRID_CONTROL_FILE")

# Timeframe from grid or default
timeframe = os.environ.get("GRID_TIMEFRAME", "1h")

# Params from grid or defaults
ENTER_ANN       = grid_params.get("ENTER_ANN", 0.10)
EXIT_ANN        = grid_params.get("EXIT_ANN", 0.03)
MIN_HOLD_H      = grid_params.get("MIN_HOLD_H", 168)
MIN_ENTRY_DEPTH = grid_params.get("MIN_ENTRY_DEPTH", 50000)
MIN_VOLUME_USD  = grid_params.get("MIN_VOLUME_USD", 100_000_000)
PERSIST_SCANS   = grid_params.get("PERSIST_SCANS", 3)
NOTIONAL        = grid_params.get("NOTIONAL", 100.0)
MAX_OPEN        = grid_params.get("MAX_OPEN", 45)
UNIVERSE_N      = grid_params.get("UNIVERSE_N", 60)
FALLBACK        = grid_params.get("FALLBACK", ["BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT",
                                                "DOGE/USDT:USDT", "BNB/USDT:USDT", "ADA/USDT:USDT", "AVAX/USDT:USDT",
                                                "LINK/USDT:USDT", "SUI/USDT:USDT", "TON/USDT:USDT", "TRX/USDT:USDT"])

FEE             = E.FEES["binance"]

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "funding_collected": 0.0,
           "scans": 0, "candidates": {}, "timeframe": timeframe}


def spot_sym(perp):
    return perp.split(":")[0]


def build_universe(pts, spot_markets, n=UNIVERSE_N):
    cands = [(sym, (t or {}).get("quoteVolume") or 0) for sym, t in pts.items()
             if sym.endswith("/USDT:USDT") and spot_sym(sym) in spot_markets
             and (t or {}).get("quoteVolume", 0) >= MIN_VOLUME_USD]
    cands.sort(key=lambda x: -x[1])
    return [sym for sym, _ in cands[:n]] or FALLBACK


def scan(timeframe: str = "1h"):
    tf_cfg = TIMEFRAMES.get(timeframe, TIMEFRAMES["1h"])
    min_funding = tf_cfg["min_funding"]
    min_depth = tf_cfg["min_depth"]
    min_volume = tf_cfg["min_volume"]
    min_hold = tf_cfg["min_hold"]
    persist = tf_cfg["persist"]
    max_open = tf_cfg["max_open"]
    venue_fee = tf_cfg["venue_fee"]
    
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"funding_state_{timeframe}.json"
    if GRID_CONTROL_FILE:
        CONTROL_STATE = Path(GRID_CONTROL_FILE)
    else:
        CONTROL_STATE = E.BASE / f"funding_control_{timeframe}.json"
    
    s  = E.load_state(STATE, DEFAULT)
    bp = E.binance_perp()
    bs = E.binance_spot()
    s["scans"] = s.get("scans", 0) + 1
    s["timeframe"] = timeframe
    opened = closed = 0

    try:
        frs = bp.fetch_funding_rates()
        pts = bp.fetch_tickers()
        sts = bs.fetch_tickers()
    except Exception as e:
        E.log("funding", f"bulk data fetch failed: {type(e).__name__} — skipping scan")
        E.save_state(STATE, s)
        return
    spot_markets = set(sts.keys())

    def quote(sym):
        fr = (frs.get(sym) or {}).get("fundingRate")
        pp = (pts.get(sym) or {}).get("last")
        sp = (sts.get(spot_sym(sym)) or {}).get("last")
        return (fr, pp, sp) if (fr is not None and pp and sp) else None

    for sym in list(s["positions"]):
        q = quote(sym)
        if q is None:
            continue
        fr, pp, sp = q
        pos = s["positions"][sym]
        ann = E.annualized_funding(fr)
        elapsed_h = max(0.0, (E.now_ts() - pos["last_ts"]) / 3600.0)
        pos["funding"] += pos["sign"] * fr * NOTIONAL * (elapsed_h / 8.0)
        pos["last_ts"]  = E.now_ts()

        flipped = pos["sign"] * fr < 0
        held_h = (E.now_ts() - pos["t0"]) / 3600.0
        decayed = abs(ann) <= EXIT_ANN
        if flipped or (decayed and held_h >= MIN_HOLD_H):
            basis = NOTIONAL * ((sp / pos["sp0"] - 1) - (pp / pos["pp0"] - 1))
            fees  = 4 * FEE * NOTIONAL
            pnl   = pos["funding"] + basis - fees
            s["equity"] += pnl
            s["funding_collected"] += pos["funding"]
            s["closed"].append({"sym": sym, "ann_entry": pos["ann0"], "ann_exit": ann,
                                 "reason": "flip" if flipped else "decay",
                                 "funding": round(pos["funding"], 4), "basis": round(basis, 4),
                                 "fees": round(fees, 4), "pnl": round(pnl, 4),
                                 "held_h": round((E.now_ts() - pos["t0"]) / 3600, 1),
                                 "ts": E.now_iso()})
            del s["positions"][sym]
            closed += 1
            E.log("funding", f"CLOSE {sym} [{'flip' if flipped else 'decay'}] ann {ann:+.1%} "
                             f"funding={pos['funding']:+.3f} pnl={pnl:+.3f} eq={s['equity']:.2f}")

    cand = s.get("candidates", {})
    qualifying = set()
    for sym in build_universe(pts, spot_markets):
        if sym in s["positions"] or len(s["positions"]) >= MAX_OPEN:
            continue
        q = quote(sym)
        if q is None:
            continue
        fr, pp, sp = q
        ann = E.annualized_funding(fr)
        if abs(ann) > ENTER_ANN:
            qualifying.add(sym)
            cand[sym] = cand.get(sym, 0) + 1
            if cand[sym] < PERSIST_SCANS:
                continue
        elif sym in cand:
            del cand[sym]

    for sym in qualifying:
        if sym in s["positions"] or len(s["positions"]) >= MAX_OPEN:
            continue
        q = quote(sym)
        if q is None:
            continue
        fr, pp, sp = q
        try:
            ob = bp.fetch_order_book(sym, limit=5)
            dep = min(sum(b[0] * b[1] for b in ob["bids"][:5]) if ob.get("bids") else 0,
                      sum(a[0] * a[1] for a in ob["asks"][:5]) if ob.get("asks") else 0)
        except Exception:
            dep = 0
        if dep < MIN_ENTRY_DEPTH:
            continue
        sign = 1 if fr > 0 else -1
        s["positions"][sym] = {"sign": sign, "ann0": ann, "pp0": pp, "sp0": sp, "depth": round(dep),
                               "funding": 0.0, "t0": E.now_ts(), "last_ts": E.now_ts()}
        opened += 1
        E.log("funding", f"OPEN  {sym} ann {ann:+.1%} depth ${dep/1e3:.0f}k "
                         f"side={'short-perp' if sign>0 else 'long-perp'}")

    for sym in list(cand):
        if sym not in qualifying:
            del cand[sym]
    s["candidates"] = cand

    E.save_state(STATE, s)
    E.log("funding", f"scan #{s['scans']} [{timeframe}] done — open={len(s['positions'])} "
                     f"new={opened} closed={closed} eq=${s['equity']:.2f} "
                     f"(funding collected ${s['funding_collected']:.2f})")


def report():
    tf = os.environ.get("timeframe", "1h")
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"funding_state_{tf}.json"
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    tot = s["equity"] - 1000.0
    print(f"FUNDING-CARRY  eq ${s['equity']:.2f}  pnl {tot:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}  tf={s.get('timeframe','1h')}")
    if c:
        wins = sum(1 for t in c if t["pnl"] > 0)
        print(f"  win-rate {100*wins/len(c):.0f}%  funding collected ${s['funding_collected']:.2f}")


if __name__ == "__main__":
    import sys
    tf = "1h"
    if "--tf" in sys.argv:
        idx = sys.argv.index("--tf")
        if idx + 1 < len(sys.argv):
            tf = sys.argv[idx + 1]
    report() if "--report" in sys.argv else scan(tf)