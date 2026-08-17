#!/usr/bin/env python3
"""Dated-futures basis (cash & carry) — paper, keyless, $0.  NON-PREDICTIVE.

Mechanism: Binance quarterly/perpetual delivery futures price differs from spot by the
cost-of-carry (interest rate differential). Long spot + short dated future → capture the
basis converging to zero at settlement. Market-neutral, definite expiry.

HONEST TRAP: basis on majors is ~1-3%/yr (under fees). Only CONTESTED delivery futures
on mid-liquidity alts offer >5%/yr net. The free tier has NO live orderbook for delivery
futures — we use LAST-TRADE (mark price) which is optimistic. Real fill = worse.

Filters: 20-220 days to expiry (avoid front-week pin + very long uncertainty), net APY > 5%,
top-of-book depth ≥ $10k both legs, volume > $50M/24h. Only enters when basis PERSISTS
>PERSIST_SCANS scans.

MULTI-FUNCTIONAL (2026-08-15):
- Cross-bot signal bus: publishes basis/ann_basis, consumes funding_rates/cross_venue_spread/hedge signals
- Multi-venue: binance delivery only (single venue for dated futures), but feeds multi-venue bots
- Multi-timeframe: 1h/4h/12h scan configs with different MIN_NET_APY thresholds
- Hedge overlay: provides quarterly basis risk data for xfund arb, funding carry basis filter
- Grid search support: reads params from GRID_PARAM_CONFIG env var
"""
import os, json, sys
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

# Params from grid or defaults
VENUE_FEE   = grid_params.get("VENUE_FEE", 0.0005)
NOTIONAL    = grid_params.get("NOTIONAL", 100.0)
MAX_OPEN    = grid_params.get("MAX_OPEN", 10)

# Multi-timeframe configs - use grid params if provided, else fall back to TIMEFRAMES
GRID_MIN_DAYS = grid_params.get("MIN_DAYS")
GRID_MAX_DAYS = grid_params.get("MAX_DAYS")
GRID_MIN_NET_APY = grid_params.get("MIN_NET_APY")
GRID_MIN_DEPTH = grid_params.get("MIN_DEPTH")
GRID_MIN_VOLUME = grid_params.get("MIN_VOLUME")
GRID_PERSIST_SCANS = grid_params.get("PERSIST_SCANS")
GRID_ML_THRESHOLD = grid_params.get("ML_THRESHOLD")

TIMEFRAMES = {
    "1h":  {"min_days": GRID_MIN_DAYS or 20, "max_days": GRID_MAX_DAYS or 220, "min_net_apy": GRID_MIN_NET_APY or 0.05, "min_depth": GRID_MIN_DEPTH or 10000, "min_volume": GRID_MIN_VOLUME or 50_000_000, "persist_scans": GRID_PERSIST_SCANS or 3, "ml_threshold": GRID_ML_THRESHOLD or 0.55},
    "4h":  {"min_days": GRID_MIN_DAYS or 30, "max_days": GRID_MAX_DAYS or 180, "min_net_apy": GRID_MIN_NET_APY or 0.06, "min_depth": GRID_MIN_DEPTH or 15000, "min_volume": GRID_MIN_VOLUME or 75_000_000, "persist_scans": GRID_PERSIST_SCANS or 2},
    "12h": {"min_days": GRID_MIN_DAYS or 60, "max_days": GRID_MAX_DAYS or 120, "min_net_apy": GRID_MIN_NET_APY or 0.07, "min_depth": GRID_MIN_DEPTH or 20000, "min_volume": GRID_MIN_VOLUME or 100_000_000, "persist_scans": GRID_PERSIST_SCANS or 2},
    "30m": {"min_days": GRID_MIN_DAYS or 14, "max_days": GRID_MAX_DAYS or 220, "min_net_apy": GRID_MIN_NET_APY or 0.035, "min_depth": GRID_MIN_DEPTH or 3000, "min_volume": GRID_MIN_VOLUME or 20000000, "persist_scans": GRID_PERSIST_SCANS or 2},
}

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "candidates": {}, "timeframe": os.environ.get("GRID_TIMEFRAME", "1h")}

DELIVERY = None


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
        # If funding is strongly negative but basis is positive, could be divergence
        if avg_funding < -0.10 and net_apy > 0.05:
            return False  # funding/basis divergence warning
    
    # 2. Cross-venue spread check: if xfund arb shows large spread for this ccy, basis may be contested
    spread_signals = get_recent_spreads(spot_sym, max_age_sec=600)
    if spread_signals:
        max_spread = max(s.payload.get("ann_spread", 0) for s in spread_signals)
        if max_spread > net_apy * 2:  # cross-venue arb more attractive than basis
            return False
    
    # 3. Hedge signal check
    hedges = get_active_hedges(max_age_sec=1200)
    for h in hedges:
        if h.payload.get("primary") == spot_sym and h.payload.get("hedge_type") == "reduce":
            return False
    
    return True


def scan(timeframe: str = "1h"):
    tf_cfg = TIMEFRAMES.get(timeframe, TIMEFRAMES["1h"])
    min_days = tf_cfg["min_days"]
    max_days = tf_cfg["max_days"]
    min_net_apy = tf_cfg["min_net_apy"]
    min_depth = tf_cfg["min_depth"]
    min_volume = tf_cfg["min_volume"]
    persist_scans = tf_cfg["persist_scans"]
    
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"basis_dated_state_{timeframe}.json"
    if GRID_CONTROL_FILE:
        CONTROL_STATE = Path(GRID_CONTROL_FILE)
    else:
        CONTROL_STATE = E.BASE / f"basis_dated_control_{timeframe}.json"
    
    s = E.load_state(STATE, DEFAULT)
    s["timeframe"] = timeframe
    s["scans"] = s.get("scans", 0) + 1
    bp = E.binance_perp()
    bs = E.binance_spot()
    bs.load_markets()
    dm = _delivery_exch()
    opened = closed = 0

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
        if net_apy < 0.01 or days_left < 2:
            captured = pos["entry_gross"] * NOTIONAL
            fees = 3 * VENUE_FEE * NOTIONAL
            pnl = captured - fees
            s["equity"] += pnl
            s["closed"].append({**pos, "exit_net_apy": round(net_apy, 4),
                                 "pnl": round(pnl, 4), "ts": E.now_iso()})
            del s["positions"][key]
            closed += 1
            E.log("basis_dated", f"CLOSE {key} gross {pos['entry_gross']*100:.2f}% "
                                   f"netAPY {pos['entry_net_apy']*100:.1f}% pnl={pnl:+.3f}")

    # Scan for new positions
    cands = s.get("candidates", {})
    for sym, m in dm.markets.items():
        if not (m.get("future") and m.get("settle") == "USDT" and m.get("expiry")):
            continue
        if not (f"{m['base']}/USDT" in bs.markets):
            continue
        days = (m["expiry"] / 1000 - E.now_ts()) / 86400
        if not (min_days < days < max_days):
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
        if cands[key] < persist_scans or len(s["positions"]) >= MAX_OPEN:
            continue
        
        # Cross-bot signal filter
        if not should_enter_from_signals(m['base'], net_apy, days, timeframe):
            continue
        
        s["positions"][key] = {
            "ccy": m["base"], "spot_sym": f"{m['base']}/USDT", "fut_sym": sym,
            "entry_gross": gross, "entry_net_apy": net_apy,
            "expiry_ts": m["expiry"] / 1000, "spot0": spot_t, "fut0": fut_t,
            "depth": dep, "vol": vol, "t0": E.now_ts(), "timeframe": timeframe}
        opened += 1
        E.log("basis_dated", f"OPEN  {m['base']} {days:.0f}d gross {gross*100:.2f}% "
                               f"net {net_apy*100:.1f}%/yr depth ${dep/1e3:.0f}k tf={timeframe}")

    # Publish basis signals to bus (skip in grid for speed)

    # Publish hedge signals
    for key, pos in s["positions"].items():
        if pos.get("entry_net_apy", 0) > 0.08:  # high basis
            publish_hedge_signal("basis", "xfund_arb", key, 0.5, "basis_dated_high_apy_hedge")

    for k in list(cands):
        if k in s["positions"]:
            del cands[k]
    s["candidates"] = cands

    E.save_state(STATE, s)
    E.log("basis_dated", f"scan #{s['scans']} [{timeframe}] open={len(s['positions'])} new={opened} "
                          f"closed={closed} eq=${s['equity']:.2f}")


def report():
    tf = os.environ.get("GRID_TIMEFRAME", "1h")
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"basis_dated_state_{tf}.json"
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"BASIS-DATED  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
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