#!/usr/bin/env python3
"""control_arms — random-entry CONTROL twins for the trading bots.  Paper, keyless, $0.

The gate checks "beats control" but there was no control, so that gate was dead. Each twin
trades the SAME universe / notional / cost as its real bot, but with RANDOM entry
selection+side and a comparable random hold, marking REAL market P&L. The logic:

  if a real bot can't beat its random twin, its "edge" is just the structural drift ANY
  position in that space captures — not entry skill. Controls MUST lose for the edge to be
  real. This is the live-bot form of the discipline strategy_zoo proved (paper winners are
  mirages without a baseline).

Five twins: funding (random symbol/side carry, real funding accrual), pairs (random pair/
side, spread return), vol (random side, IV−RV), xfund (random venue pair), basis_dated
(random spot/fut carry). Random hold per position. Read-only to the real books; writes
only *_control.json. Run every 5 min like the scanners.

MULTI-FUNCTIONAL (2026-08-15):
- Multi-timeframe: 1h/4h/12h scan configs with independent hold ranges
- Grid search support: reads params from GRID_PARAM_CONFIG env var
"""
import os, json, random, math
from pathlib import Path
import edgelib as E

# Load grid config if running in grid search
GRID_PARAM_CONFIG = os.environ.get("GRID_PARAM_CONFIG")
if GRID_PARAM_CONFIG and os.path.exists(GRID_PARAM_CONFIG):
    with open(GRID_PARAM_CONFIG) as f:
        grid_params = json.load(f)
    import edgelib as E
    E.log("control", f"Loaded params from {GRID_PARAM_CONFIG}: {grid_params}")
else:
    grid_params = {}

# State/Control files from grid or default
GRID_STATE_FILE = os.environ.get("GRID_STATE_FILE")
GRID_CONTROL_FILE = os.environ.get("GRID_CONTROL_FILE")
GRID_TIMEFRAME = os.environ.get("GRID_TIMEFRAME", "1h")

# Multi-timeframe hold ranges
HOLD_RANGES = {
    "1h":  {"funding": (24, 96), "pairs": (24, 120), "vol": (48, 168), "xfund": (24, 168), "basis_dated": (48, 168)},
    "4h":  {"funding": (48, 144), "pairs": (48, 180), "vol": (72, 240), "xfund": (48, 240), "basis_dated": (72, 240)},
    "12h": {"funding": (96, 240), "pairs": (96, 360), "vol": (120, 480), "xfund": (96, 480), "basis_dated": (120, 480)},
    "30m": {"funding": (12, 48), "pairs": (12, 72), "vol": (24, 96), "xfund": (12, 96), "basis_dated": (24, 96)},
}

NOTIONAL = 100.0
FEE = 0.0005
P_OPEN = 0.5
CAP = 12

FUND_UNIV = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "SUI",
             "TON", "TRX", "LTC", "DOT", "NEAR", "UNI", "ATOM", "FIL", "BCH", "XLM"]
PAIR_UNIV = [("ETH", "BTC"), ("SOL", "ETH"), ("BNB", "BTC"), ("LTC", "BTC"),
             ("AVAX", "SOL"), ("LINK", "ETH"), ("ADA", "BNB"), ("DOT", "ETH")]


def perp(x): return f"{x}/USDT:USDT"
def spot(x): return f"{x}/USDT"


# ── funding control ──────────────────────────────────────────────────────────
def funding_control(timeframe: str = "1h"):
    hold_min, hold_max = HOLD_RANGES[timeframe]["funding"]
    # State file per timeframe
    if GRID_STATE_FILE:
        STATE = Path(GRID_STATE_FILE)
    else:
        STATE = E.BASE / f"funding_control_{timeframe}.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": timeframe})
    s["scans"] += 1
    bp, bs = E.binance_perp(), E.binance_spot()
    try:
        frs, pts, sts = bp.fetch_funding_rates(), bp.fetch_tickers(), bs.fetch_tickers()
    except Exception:
        E.save_state(STATE, s); return s
    def q(x):
        fr = (frs.get(perp(x)) or {}).get("fundingRate")
        pp = (pts.get(perp(x)) or {}).get("last")
        sp = (sts.get(spot(x)) or {}).get("last")
        return (fr, pp, sp) if (fr is not None and pp and sp) else None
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
    if len(s["positions"]) < CAP and random.random() < P_OPEN:
        x = random.choice(FUND_UNIV); r = q(x)
        if r and x not in {p["x"] for p in s["positions"].values()}:
            fr, pp, sp = r
            s["positions"][f"c{s['scans']}_{x}"] = {
                "x": x, "sign": random.choice([1, -1]), "pp0": pp, "sp0": sp,
                "funding": 0.0, "t0": E.now_ts(), "last_ts": E.now_ts(),
                "hold_h": random.uniform(hold_min, hold_max)}
    E.save_state(STATE, s); return s


# ── pairs control ────────────────────────────────────────────────────────────
def pairs_control(timeframe: str = "1h"):
    hold_min, hold_max = HOLD_RANGES[timeframe]["pairs"]
    if GRID_CONTROL_FILE:
        STATE = Path(GRID_CONTROL_FILE)
    else:
        STATE = E.BASE / f"pairs_control_{timeframe}.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": timeframe})
    s["scans"] += 1
    bp = E.binance_perp()
    syms = sorted({perp(a) for a, b in PAIR_UNIV} | {perp(b) for a, b in PAIR_UNIV})
    try:
        ts = bp.fetch_tickers(syms)
    except Exception:
        E.save_state(STATE, s); return s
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
                "t0": E.now_ts(), "hold_h": random.uniform(hold_min, hold_max)}
    E.save_state(STATE, s); return s


# ── vol control ──────────────────────────────────────────────────────────────
def vol_control(timeframe: str = "1h"):
    hold_min, hold_max = HOLD_RANGES[timeframe]["vol"]
    STATE = E.BASE / f"vol_control_{timeframe}.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": timeframe})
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
            mark = pos["sign"] * VEGA * (pos["iv0"] - rv)
            s["equity"] += mark
            s["closed"].append({"pnl": round(mark, 4), "ccy": pos["ccy"], "ts": E.now_iso()})
            del s["positions"][k]
    if len(s["positions"]) < 4 and random.random() < P_OPEN:
        ccy = random.choice(["BTC", "ETH"]); r = iv_rv(ccy)
        if r and ccy not in {p["ccy"] for p in s["positions"].values()}:
            iv, rv = r
            s["positions"][f"c{s['scans']}_{ccy}"] = {
                "ccy": ccy, "sign": random.choice([1, -1]), "iv0": iv,
                "t0": E.now_ts(), "hold_h": random.uniform(hold_min, hold_max)}
    E.save_state(STATE, s); return s


# ── xfund control (random venue pair/assignment) ─────────────────────────────
def xfund_control(timeframe: str = "1h"):
    hold_min, hold_max = HOLD_RANGES[timeframe]["xfund"]
    STATE = E.BASE / f"xfund_control_{timeframe}.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": timeframe})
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
        pos["collected"] += (fa - fb) * NOTIONAL * (elapsed_h / 8.0)
        pos["last_ts"] = E.now_ts()
        if (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            pnl = pos["collected"] - (vfee[pos["a"]] + vfee[pos["b"]]) * 2 * NOTIONAL
            s["equity"] += pnl
            s["closed"].append({"pnl": round(pnl, 4), "x": pos["x"], "ts": E.now_iso()})
            del s["positions"][k]
    if len(s["positions"]) < CAP and random.random() < P_OPEN:
        x = random.choice(FUND_UNIV); a, b = random.sample(list(vfee), 2)
        if fund(a, x) is not None and fund(b, x) is not None and x not in {p["x"] for p in s["positions"].values()}:
            s["positions"][f"c{s['scans']}_{x}"] = {"x": x, "a": a, "b": b, "collected": 0.0,
                "t0": E.now_ts(), "last_ts": E.now_ts(), "hold_h": random.uniform(hold_min, hold_max)}
    E.save_state(STATE, s); return s


# ── basis_dated control (random spot/fut carry) ──────────────────────────────
def basis_dated_control(timeframe: str = "1h"):
    hold_min, hold_max = HOLD_RANGES[timeframe]["basis_dated"]
    STATE = E.BASE / f"basis_dated_control_{timeframe}.json"
    s = E.load_state(STATE, {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0, "timeframe": timeframe})
    s["scans"] += 1
    import ccxt
    dm = ccxt.binance({"options": {"defaultType": "delivery"}, "enableRateLimit": True})
    dm.load_markets()
    bs = E.binance_spot()
    bs.load_markets()
    for k in list(s["positions"]):
        pos = s["positions"][k]
        try:
            spot_t = bs.fetch_ticker(pos["spot_sym"]).get("last")
            fut_t  = dm.fetch_ticker(pos["fut_sym"]).get("last")
        except Exception:
            continue
        if not spot_t or not fut_t:
            continue
        days_left = (pos["expiry_ts"] - E.now_ts()) / 86400.0
        gross = (fut_t - spot_t) / spot_t
        net_apy = gross * 365 / max(days_left, 1) - 3 * 0.0005 * 365 / max(days_left, 1)
        if net_apy < 0.01 or days_left < 2 or (E.now_ts() - pos["t0"]) / 3600.0 >= pos["hold_h"]:
            captured = pos["entry_gross"] * 100.0
            fees = 3 * 0.0005 * 100.0
            pnl = captured - fees
            s["equity"] += pnl
            s["closed"].append({"pnl": round(pnl, 4), "ccy": pos["ccy"], "ts": E.now_iso()})
            del s["positions"][k]
    cands = []
    for sym, m in dm.markets.items():
        if not (m.get("future") and m.get("settle") == "USDT" and m.get("expiry")):
            continue
        if not (f"{m['base']}/USDT" in bs.markets):
            continue
        days = (m["expiry"] / 1000 - E.now_ts()) / 86400
        if not (20 < days < 220):
            continue
        try:
            spot_t = bs.fetch_ticker(f"{m['base']}/USDT").get("last")
            fut_t  = dm.fetch_ticker(sym).get("last")
        except Exception:
            continue
        if not spot_t or not fut_t:
            continue
        gross = (fut_t - spot_t) / spot_t
        net_apy = gross * 365 / days - 3 * 0.0005 * 365 / days
        if net_apy < 0.05:
            continue
        cands.append((sym, m["base"], spot_t, fut_t, gross, net_apy, m["expiry"] / 1000))
    if len(s["positions"]) < 10 and random.random() < 0.5 and cands:
        sym, ccy, spot_t, fut_t, gross, net_apy, expiry_ts = random.choice(cands)
        s["positions"][f"c{s['scans']}_{ccy}"] = {
            "ccy": ccy, "spot_sym": f"{ccy}/USDT", "fut_sym": sym,
            "entry_gross": gross, "entry_net_apy": net_apy,
            "expiry_ts": expiry_ts, "spot0": spot_t, "fut0": fut_t,
            "t0": E.now_ts(), "hold_h": random.uniform(hold_min, hold_max)}
    E.save_state(STATE, s); return s


def run(timeframe: str = "1h"):
    out = []
    for name, fn in [("funding", funding_control), ("pairs", pairs_control),
                     ("vol", vol_control), ("xfund", xfund_control),
                     ("basis_dated", basis_dated_control)]:
        try:
            s = fn(timeframe)
            n = len(s["closed"])
            out.append(f"{name} ctrl [{timeframe}]: eq ${s['equity']:.2f} pnl {s['equity']-1000:+.2f} closed {n} open {len(s['positions'])}")
        except Exception as e:
            out.append(f"{name} ctrl [{timeframe}]: ERROR {type(e).__name__}")
    E.log("control", " | ".join(out))


if __name__ == "__main__":
    import sys
    tf = "1h"
    if "--tf" in sys.argv:
        idx = sys.argv.index("--tf")
        if idx + 1 < len(sys.argv):
            tf = sys.argv[idx + 1]
    run(tf)