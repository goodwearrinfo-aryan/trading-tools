#!/usr/bin/env python3
"""edge-capacity-auditor — keyless, $0, read-only. The realism sentinel.

The funding bot fills extreme-funding alts (SAHARA −36%, RE −154%, LAYER −240%/yr). Those
spreads are REAL but the capacity is tiny — thin/new tokens with shallow books, so the
paper funding-collected wildly overstates capturable money. This agent grades each open
carry by REAL liquidity (24h quote volume + top-of-book depth, keyless) and flags the ones
where the paper edge can't actually be taken. Operationalizes the standing honesty flag:
paper funding ≠ real. Read-only; flags, never closes. iMessage on a NEW thin-carry warning.
"""
import json, subprocess
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E

STATE = E.BASE / "capacity_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"
THIN_VOL_USD   = 50_000_000      # < $50M/24h = thin for a market-neutral carry
SHALLOW_DEPTH  = 20_000          # < $20k within top-of-book = shallow
NOTIONAL       = 100.0           # the bot's per-leg paper notional


def imessage(msg):
    if E.in_github_actions():
        E.gh_notify(msg)
        return
    if not IMESSAGE_TARGET:
        return
    try:
        msg = msg.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e",
                        f'tell application "Messages" to send "{msg}" to buddy "{IMESSAGE_TARGET}"'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def run():
    p = E.BASE / "funding_state.json"
    if not p.exists():
        print("[capacity] no funding state"); return
    s = json.loads(p.read_text())
    carries = list(s.get("positions", {}).keys())
    if not carries:
        print(f"{datetime.now(timezone.utc).isoformat()}  [capacity] no open carries"); return

    bp = E.binance_perp()
    try:
        tickers = bp.fetch_tickers(carries)
    except Exception:
        tickers = {}
    thin = []
    for sym in carries:
        t = tickers.get(sym) or {}
        vol = t.get("quoteVolume") or 0
        # quick depth probe (top-of-book), fail-soft
        depth = None
        try:
            ob = bp.fetch_order_book(sym, limit=5)
            depth = sum(px * qty for px, qty in ob["bids"][:5]) if ob.get("bids") else 0
        except Exception:
            pass
        flags = []
        if vol < THIN_VOL_USD:
            flags.append(f"vol ${vol/1e6:.0f}M")
        if depth is not None and depth < SHALLOW_DEPTH:
            flags.append(f"depth ${depth/1e3:.0f}k")
        if flags:
            thin.append(f"{sym.split('/')[0]} ({', '.join(flags)})")

    ts = datetime.now(timezone.utc).isoformat()
    share = f"{len(thin)}/{len(carries)}"
    print(f"{ts}  [capacity] {share} open carries are THIN (paper funding overstates real edge): "
          + (", ".join(thin) if thin else "none — all carries are liquid"), flush=True)

    prev = json.loads(STATE.read_text()).get("thin", []) if STATE.exists() else []
    new = [x for x in thin if x not in prev]
    if new:
        imessage(f"[edge-capacity] {len(thin)}/{len(carries)} carries thin — paper funding ≠ real: "
                 + ", ".join(new)[:300])
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"thin": thin, "total": len(carries), "ts": ts}, indent=2))
    tmp.replace(STATE)


if __name__ == "__main__":
    import errno as _errno, sys as _sys
    try:
        run()
    except OSError as _e:
        # Degrade on the iCloud CloudDocs sync lock (EDEADLK / errno 11):
        # a sustained lock can exhaust the icloud_edeadlk retry budget and
        # raise mid-cycle. Skipping ONE cycle (exit 0) is correct — the next
        # run is clean once sync settles — and stops a transient OS lock from
        # tripping the dead-job alarm. Any OTHER error still crashes loudly.
        if getattr(_e, "errno", None) == _errno.EDEADLK:
            _sys.stderr.write("degraded: iCloud sync lock (EDEADLK); skipped this cycle, exit 0\n")
            _sys.exit(0)
        raise
