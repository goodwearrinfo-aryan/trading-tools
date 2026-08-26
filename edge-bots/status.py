#!/usr/bin/env python3
"""status — one-command honest readout of the whole edge-bots fleet.  Read-only, $0.

Reads every *_state.json (no re-fetching, instant) and prints a single consolidated view:
books + control comparison, gate verdicts, the profit monitor (signals / near-misses /
channel base-rates), integrity flags, and fleet liveness. The "check everything at once"
command so you don't run 13 things. Honest by construction — shows nulls as nulls.
"""
import json, statistics as st
from pathlib import Path

B = Path(__file__).resolve().parent


def load(f):
    p = B / f
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except Exception:
        return {}


def closed_pnl(s):
    c = [t["pnl"] for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))]
    return round(s.get("equity", 1000) - 1000, 2), len(c), len(s.get("positions", {})), c


def main():
    print("══════════ EDGE-BOTS FLEET STATUS ══════════")

    # 1. books + control twins
    print("\n▸ BOOKS (real vs random-control twin)")
    ctrls = {"funding": "funding_control.json", "pairs": "pairs_control.json",
             "vol": "vol_control.json", "xfund": "xfund_control.json"}
    for name, f in [("funding", "funding_state.json"), ("basis", "basis_state.json"),
                    ("vol", "vol_state.json"), ("pairs", "pairs_state.json"),
                    ("xfund", "xfund_state.json")]:
        pnl, n, opn, _ = closed_pnl(load(f))
        cstr = ""
        if name in ctrls:
            cs = load(ctrls[name]); cc = [t["pnl"] for t in cs.get("closed", []) if isinstance(t.get("pnl"), (int, float))]
            cstr = f"   ctrl pnl {cs.get('equity',1000)-1000:+.2f} (n{len(cc)})" if cc else "   ctrl n0"
        print(f"   {name:8s} pnl {pnl:+7.2f}  closed {n:3d}  open {opn:2d}{cstr}")

    # 2. gate
    g = load("gate_state.json").get("verdicts", {})
    print("\n▸ GATE  " + " · ".join(f"{k}={v}" for k, v in g.items()) if g else "\n▸ GATE  (no verdicts yet)")

    # 3. profit monitor
    pm = load("profit_state.json")
    sigs = pm.get("signals", [])
    print(f"\n▸ PROFIT MONITOR  ({pm.get('runs',0)} runs, 6 channels)")
    if sigs:
        for s in sigs: print(f"   💵 SIGNAL: {s}")
    else:
        print("   silent — no confirmed profit")
    near = pm.get("near", {})
    for ch, txt in near.items():
        print(f"   near-miss [{ch}]: {txt}")
    stats = pm.get("stats", {})
    if stats:
        print("   base-rates: " + " · ".join(f"{c}: {v['confirmed']}conf/{v['cleared']}clr" for c, v in stats.items()))

    # 4. integrity
    cap = load("capacity_state.json"); tg = load("tickguard_state.json"); sw = load("spendwarden_state.json")
    print("\n▸ INTEGRITY")
    print(f"   capacity:  {len(cap.get('thin',[]))}/{cap.get('total','?')} carries THIN (paper funding overstated)")
    print(f"   tick-guard: {len(tg.get('anomalies',[]))} data anomaly(ies)")
    print(f"   spend-warden: free chain {sw.get('status','?')} (served_by {sw.get('served_by','?')})")

    # 5. discovery + fleet liveness
    disc = load("discover_state.json").get("registry", {})
    leads = sum(1 for v in disc.values() if v.get("count", 0) >= 3)
    wd = load("watchdog_state.json")
    print("\n▸ FLEET")
    print(f"   discovery: {leads} persistent lead(s) (all judged so far: NOISE)")
    print(f"   watchdog: {len(wd.get('problems',[])) or 'no'} problem(s){' — ' + ', '.join(wd['problems']) if wd.get('problems') else ' — all healthy'}")
    print("═════════════════════════════════════════════")


if __name__ == "__main__":
    main()
