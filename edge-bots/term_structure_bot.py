#!/usr/bin/env python3
"""Term-Structure Basis Bot — captures quarterly/perp basis convergence + roll yield.

Edge: When dated futures trade at a premium to perp (contango), long spot + short dated future
captures basis converging to zero at expiry. Roll quarterly: close expiring, open next quarter.

Mechanism:
1. Scan Binance delivery futures (quarterly) vs perp basis
2. Enter when net APY > threshold after fees
3. Hold to expiry or until basis reverts
4. Roll: at 2 weeks before expiry, close current, open next quarter
5. Hedge: delta-neutral (long spot + short future)

MULTI-FUNCTIONAL:
- Cross-bot signal bus: publishes quarterly_basis, roll_yield, expiry_schedule
- Consumes: funding_rates (carry confirmation), xfund_spreads (basis risk), hedge_signals
- Multi-timeframe: 1h (scan), 4h (position mgmt), 12h (roll scheduling)
- Grid search ready: reads params from GRID_PARAM_CONFIG
"""
import os, json, sys, time
from pathlib import Path
import edgelib as E
from shared.signal_bus import (
    publish_basis, get_recent_funding_rates, get_recent_spreads,
    get_active_hedges, publish_hedge_signal
)
from ml_infer import get_filter, ml_entry_signal

# Load grid config if running in grid search
GRID_PARAM_CONFIG = os.environ.get("GRID_PARAM_CONFIG")
if GRID_PARAM_CONFIG and os.path.exists(GRID_PARAM_CONFIG):
    with open(GRID_PARAM_CONFIG) as f:
        grid_params = json.load(f)
else:
    grid_params = {}

# State file from grid or default - use timeframe-specific state files
GRID_STATE_FILE = os.environ.get("GRID_STATE_FILE")
GRID_CONTROL_FILE = os.environ.get("GRID_CONTROL_FILE")

# Multi-timeframe configs - use grid params if provided, else fall back to TIMEFRAMES
GRID_MIN_DAYS = grid_params.get("MIN_DAYS")
GRID_MAX_DAYS = grid_params.get("MAX_DAYS")
GRID_MIN_NET_APY = grid_params.get("MIN_NET_APY")
GRID_MIN_DEPTH = grid_params.get("MIN_DEPTH")
GRID_MIN_VOLUME = grid_params.get("MIN_VOLUME")
GRID_PERSIST_SCANS = grid_params.get("PERSIST_SCANS")
GRID_ML_THRESHOLD = grid_params.get("ML_THRESHOLD")
GRID_MAX_OPEN = grid_params.get("MAX_OPEN")
GRID_ROLL_BUFFER = grid_params.get("ROLL_BUFFER_DAYS")

TIMEFRAMES = {
    "1h":  {"min_days": GRID_MIN_DAYS or 14, "max_days": GRID_MAX_DAYS or 120, "min_net_apy": GRID_MIN_NET_APY or 0.015, "min_depth": GRID_MIN_DEPTH or 3000, "min_volume": GRID_MIN_VOLUME or 30_000_000, "persist_scans": GRID_PERSIST_SCANS or 3, "max_open": GRID_MAX_OPEN or 8, "roll_buffer": GRID_ROLL_BUFFER or 14, "ml_threshold": GRID_ML_THRESHOLD or 0.55},
    "4h":  {"min_days": GRID_MIN_DAYS or 21, "max_days": GRID_MAX_DAYS or 90, "min_net_apy": GRID_MIN_NET_APY or 0.025, "min_depth": GRID_MIN_DEPTH or 5000, "min_volume": GRID_MIN_VOLUME or 50_000_000, "persist_scans": GRID_PERSIST_SCANS or 2, "max_open": GRID_MAX_OPEN or 8, "roll_buffer": GRID_ROLL_BUFFER or 14},
    "12h": {"min_days": GRID_MIN_DAYS or 30, "max_days": GRID_MAX_DAYS or 60, "min_net_apy": GRID_MIN_NET_APY or 0.035, "min_depth": GRID_MIN_DEPTH or 8000, "min_volume": GRID_MIN_VOLUME or 75_000_000, "persist_scans": GRID_PERSIST_SCANS or 2, "max_open": GRID_MAX_OPEN or 6, "roll_buffer": GRID_ROLL_BUFFER or 14},
    "30m": {"min_days": GRID_MIN_DAYS or 14, "max_days": GRID_MAX_DAYS or 120, "min_net_apy": GRID_MIN_NET_APY or 0.01, "min_depth": GRID_MIN_DEPTH or 2000, "min_volume": GRID_MIN_VOLUME or 20_000_000, "persist_scans": GRID_PERSIST_SCANS or 2, "max_open": GRID_MAX_OPEN or 10, "roll_buffer": GRID_ROLL_BUFFER or 14},
}

NOTIONAL  = grid_params.get("NOTIONAL", 100.0)
VENUE_FEE = 0.0005

DELIVERY = None
SPOT = E.binance_spot()
SPOT.load_markets()

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "candidates": {}, 
           "roll_schedule": {}, "timeframe": os.environ.get("GRID_TIMEFRAME", "1h")}


def _delivery_exch():
    global DELIVERY
    if DELIVERY is None:
        import ccxt
        DELIVERY = ccxt.binance({"options": {"defaultType": "delivery"}, "enableRateLimit": True})
        DELIVERY.load_markets()
    return DELIVERY


def should_enter_from_signals(ccy: str, net_apy: float, days: float, timeframe: str) -> bool:
    """Cross-bot signal filters for entry."""
    spot_sym = f"{ccy}/USDT"
    
    # 1. Funding rate confirmation: positive funding supports positive basis
    funding_signals = get_recent_funding_rates(spot_sym, venue="binance", max_age_sec=300)
    if funding_signals:
        avg_funding = sum(s.payload.get("ann_rate", 0) for s in funding_signals) / len(funding_signals)
        if avg_funding < -0.10 and net_apy > 0.05:
            return False  # funding/basis divergence warning
    
    # 2. Cross-venue spread check: if xfund arb shows large spread, basis may be contested
    spread_signals = get_recent_spreads(spot_sym, max_age_sec=600)
    if spread_signals:
        max_spread = max(s.payload.get("ann_spread", 0) for s in spread_signals)
        if max_spread > net_apy * 2:
            return False
    
    # 3. Hedge signal check
    hedges = get_active_hedges(max_age_sec=1200)
    for h in hedges:
        if h.payload.get("primary") == spot_sym and h.payload.get("hedge_type") == "reduce":
            return False
    
    return True


def get_quarterly_contracts():
    """Get all USDT-settled delivery contracts with reasonable expiry (30-180 days)."""
    dm = _delivery_exch()
    contracts = []
    now = time.time()
    for sym, m in dm.markets.items():
        if not (m.get("future") and m.get("settle") == "USDT" and m.get("expiry")):
            continue
        days = (m["expiry"] / 1000 - now) / 86400
        # Allow wider range for quarterly-ish contracts
        if 30 <= days <= 180:
            contracts.append((sym, m))
    return contracts


def scan(timeframe: str = "1h"):
    tf_cfg = TIMEFRAMES.get(timeframe, TIMEFRAMES["1h"])
    min_days = tf_cfg["min_days"]
    max_days = tf_cfg["max_days"]
    min_net_apy = tf_cfg["min_net_apy"]
    min_depth = tf_cfg["min_depth"]
    min_volume = tf_cfg["min_volume"]
    persist_scans = tf_cfg["persist_scans"]
    max_open = tf_cfg["max_open"]
    roll_buffer = tf_cfg["roll_buffer"]
    
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"term_structure_state_{timeframe}.json"
    if GRID_CONTROL_FILE:
        CONTROL_STATE = Path(GRID_CONTROL_FILE)
    else:
        CONTROL_STATE = E.BASE / f"term_structure_control_{timeframe}.json"
    
    s = E.load_state(STATE, DEFAULT)
    s["timeframe"] = timeframe
    s["scans"] = s.get("scans", 0) + 1
    bs = SPOT
    dm = _delivery_exch()
    opened = closed = 0

    # Load candidates from state (persist across scans)
    cands = s.get("candidates", {})

    # Manage existing positions
    for key in list(s["positions"]):
        pos = s["positions"][key]
        try:
            spot_t = bs.fetch_ticker(pos["spot_sym"]).get("last")
            fut_t  = dm.fetch_ticker(pos["fut_sym"]).get("last")
        except Exception:
            continue
        if not spot_t or not fut_t:
            continue
        days_left = (pos["expiry_ts"] - E.now_ts()) / 86400.0
        gross = (fut_t - spot_t) / spot_t
        net_apy = gross * 365 / max(days_left, 1) - 3 * VENUE_FEE * 365 / max(days_left, 1)
        
        # Check roll trigger
        should_roll = days_left <= roll_buffer and pos.get("roll_count", 0) < 3
        
        if net_apy < 0.01 or days_left < 2 or should_roll:
            captured = pos["entry_gross"] * NOTIONAL
            fees = 3 * VENUE_FEE * NOTIONAL
            pnl = captured - fees
            s["equity"] += pnl
            s["closed"].append({**pos, "exit_net_apy": round(net_apy, 4),
                                 "pnl": round(pnl, 4), "ts": E.now_iso(),
                                 "rolled": should_roll, "days_left": days_left})
            del s["positions"][key]
            closed += 1
            E.log("term_structure", f"CLOSE {key} gross {pos['entry_gross']*100:.2f}% "
                                       f"netAPY {pos['entry_net_apy']*100:.1f}% pnl={pnl:+.3f} "
                                       f"{'ROLLED' if should_roll else 'EXPIRED'}")
            
            # Schedule roll if applicable
            if should_roll:
                ccy = pos["ccy"]
                s["roll_schedule"][ccy] = E.now_ts() + 3600  # Roll in 1 hour

    # Execute scheduled rolls
    for ccy, roll_time in list(s["roll_schedule"].items()):
        if E.now_ts() >= roll_time:
            del s["roll_schedule"][ccy]
            # Find next quarterly contract for this ccy
            contracts = get_quarterly_contracts()
            for sym, m in contracts:
                if m["base"] == ccy:
                    try:
                        spot_t = bs.fetch_ticker(f"{ccy}/USDT").get("last")
                        fut_t  = dm.fetch_ticker(sym).get("last")
                    except Exception:
                        continue
                    if not spot_t or not fut_t:
                        continue
                    days = (m["expiry"] / 1000 - E.now_ts()) / 86400
                    if not (min_days < days < max_days):
                        continue
                    gross = (fut_t - spot_t) / spot_t
                    net_apy = gross * 365 / days - 3 * VENUE_FEE * 365 / days
                    if net_apy < min_net_apy:
                        continue
                    # Check depth/volume
                    try:
                        ob_s = bs.fetch_order_book(f"{ccy}/USDT", limit=5)
                        ob_f = dm.fetch_order_book(sym, limit=5)
                        d_s = sum(b[0]*b[1] for b in ob_s["bids"][:5]) if ob_s.get("bids") else 0
                        d_f = sum(b[0]*b[1] for b in ob_f["bids"][:5]) if ob_f.get("bids") else 0
                        dep = min(d_s, d_f)
                    except Exception:
                        dep = 0
                    if dep < min_depth:
                        continue
                    try:
                        vol = bs.fetch_ticker(f"{ccy}/USDT").get("quoteVolume", 0)
                    except Exception:
                        vol = 0
                    if vol < min_volume:
                        continue
                    
                    # Check signals
                    if not should_enter_from_signals(ccy, net_apy, days, timeframe):
                        continue
                    
                    key = f"{ccy}|{sym}"
                    s["positions"][key] = {
                        "ccy": ccy, "spot_sym": f"{ccy}/USDT", "fut_sym": sym,
                        "entry_gross": gross, "entry_net_apy": net_apy,
                        "expiry_ts": m["expiry"] / 1000, "spot0": spot_t, "fut0": fut_t,
                        "depth": dep, "vol": vol, "t0": E.now_ts(), "timeframe": timeframe,
                        "roll_count": pos.get("roll_count", 0) + 1}
                    opened += 1
                    E.log("term_structure", f"ROLL {ccy} -> {sym} {days:.0f}d gross {gross*100:.2f}% "
                                           f"net {net_apy*100:.1f}%/yr roll#{pos.get('roll_count',0)+1}")
                    break

    # Scan for new positions (not rolling)
    contracts = get_quarterly_contracts()
    for sym, m in contracts:
        if not (f"{m['base']}/USDT" in bs.markets):
            continue
        days = (m["expiry"] / 1000 - E.now_ts()) / 86400
        if not (min_days < days < max_days):
            continue
        # Skip if we already have a position for this ccy
        if any(p["ccy"] == m["base"] for p in s["positions"].values()):
            continue
        try:
            spot_t = bs.fetch_ticker(f"{m['base']}/USDT").get("last")
            fut_t  = dm.fetch_ticker(sym).get("last")
        except Exception:
            continue
        if not spot_t or not fut_t:
            continue
        gross = (fut_t - spot_t) / spot_t
        net_apy = gross * 365 / days - 3 * VENUE_FEE * 365 / days
        if net_apy < min_net_apy:
            continue
        try:
            ob_s = bs.fetch_order_book(f"{m['base']}/USDT", limit=5)
            ob_f = dm.fetch_order_book(sym, limit=5)
            d_s = sum(b[0]*b[1] for b in ob_s["bids"][:5]) if ob_s.get("bids") else 0
            d_f = sum(b[0]*b[1] for b in ob_f["bids"][:5]) if ob_f.get("bids") else 0
            dep = min(d_s, d_f)
        except Exception:
            dep = 0
        if dep < min_depth:
            continue
        try:
            vol = bs.fetch_ticker(f"{m['base']}/USDT").get("quoteVolume", 0)
        except Exception:
            vol = 0
        if vol < min_volume:
            continue
        
        key = f"{m['base']}|{sym}"
        cands[key] = cands.get(key, 0) + 1
        if cands[key] < persist_scans or len(s["positions"]) >= max_open:
            continue
        
        if not should_enter_from_signals(m['base'], net_apy, days, timeframe):
            continue
        
        s["positions"][key] = {
            "ccy": m["base"], "spot_sym": f"{m['base']}/USDT", "fut_sym": sym,
            "entry_gross": gross, "entry_net_apy": net_apy,
            "expiry_ts": m["expiry"] / 1000, "spot0": spot_t, "fut0": fut_t,
            "depth": dep, "vol": vol, "t0": E.now_ts(), "timeframe": timeframe,
            "roll_count": 0}
        opened += 1
        E.log("term_structure", f"OPEN  {m['base']} {days:.0f}d gross {gross*100:.2f}% "
                               f"net {net_apy*100:.1f}%/yr depth ${dep/1e3:.0f}k tf={timeframe}")

    # Prune candidates that no longer qualify (not in current scan)
    qualifying_keys = set()
    for sym, m in contracts:
        if not (f"{m['base']}/USDT" in bs.markets):
            continue
        days = (m["expiry"] / 1000 - E.now_ts()) / 86400
        if not (min_days < days < max_days):
            continue
        if any(p["ccy"] == m["base"] for p in s["positions"].values()):
            continue
        try:
            spot_t = bs.fetch_ticker(f"{m['base']}/USDT").get("last")
            fut_t  = dm.fetch_ticker(sym).get("last")
        except Exception:
            continue
        if not spot_t or not fut_t:
            continue
        gross = (fut_t - spot_t) / spot_t
        net_apy = gross * 365 / days - 3 * VENUE_FEE * 365 / days
        if net_apy < min_net_apy:
            continue
        try:
            ob_s = bs.fetch_order_book(f"{m['base']}/USDT", limit=5)
            ob_f = dm.fetch_order_book(sym, limit=5)
            d_s = sum(b[0]*b[1] for b in ob_s["bids"][:5]) if ob_s.get("bids") else 0
            d_f = sum(b[0]*b[1] for b in ob_f["bids"][:5]) if ob_f.get("bids") else 0
            dep = min(d_s, d_f)
        except Exception:
            continue
        if dep < min_depth:
            continue
        try:
            vol = bs.fetch_ticker(f"{m['base']}/USDT").get("quoteVolume", 0)
        except Exception:
            continue
        if vol < min_volume:
            continue
        
        key = f"{m['base']}|{sym}"
        qualifying_keys.add(key)
    
    # Prune candidates that no longer qualify
    for k in list(cands):
        if k not in qualifying_keys:
            del cands[k]

    # Publish signals
    for key, pos in s["positions"].items():
        ccy = pos["ccy"]
        spot_sym = f"{ccy}/USDT"
        days_left = (pos["expiry_ts"] - E.now_ts()) / 86400.0
        gross = pos["entry_gross"]
        ann_basis = gross * 365 / max(days_left, 1)
        publish_basis(spot_sym, "binance", gross, ann_basis, int(days_left), timeframe)
        # Also publish roll yield signal
        publish_hedge_signal("roll_yield", "term_structure", ccy, 1.0, "quarterly_roll_capture")

    s["candidates"] = cands

    E.save_state(STATE, s)
    E.log("term_structure", f"scan #{s['scans']} [{timeframe}] open={len(s['positions'])} new={opened} "
                          f"closed={closed} eq=${s['equity']:.2f}")


def report():
    tf = os.environ.get("GRID_TIMEFRAME", "1h")
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"term_structure_state_{tf}.json"
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"TERM-STRUCTURE  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}  tf={s.get('timeframe','1h')}")
    if c:
        wins = sum(1 for t in c if t["pnl"] > 0)
        rolled = sum(1 for t in c if t.get("rolled", False))
        print(f"  win-rate {100*wins/len(c):.0f}%  rolled {rolled}")


if __name__ == "__main__":
    import sys
    tf = "1h"
    if "--tf" in sys.argv:
        idx = sys.argv.index("--tf")
        if idx + 1 < len(sys.argv):
            tf = sys.argv[idx + 1]
    report() if "--report" in sys.argv else scan(tf)