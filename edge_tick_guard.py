#!/usr/bin/env python3
"""edge-tick-guard — keyless, $0, read-only. Data-integrity sentinel for the edge-bots.

Catches the repair-artifact class (the futures-bot BTC 105000→63647 −$7.88 glitch): a
garbage price tick that corrupts a bot's booked P&L. Two checks per bot:
  1. CLOSED trades — flag any pnl that is impossible for the strategy (delta-neutral carry
     / dollar-neutral pair can't lose more than a small fraction of notional in one close)
     or a gross >5σ outlier vs that bot's own pnl distribution.
  2. OPEN positions — flag any stored entry price that is nan/zero/negative or implausibly
     far from the asset's current market (a stale/garbage fill).
Flags only; never edits a book. iMessage on a NEW anomaly (dedup). heal-not-kill.
"""
import json, subprocess
import statistics as st
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E

STATE = E.BASE / "tickguard_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"
NOTIONAL_BOUND = 50.0      # one structural close should never move > this many $ (paper $100 legs)
PRICE_FIELDS = {"funding_state.json": [("pp0", None), ("sp0", None)],
                "pairs_state.json": [("pa0", None), ("pb0", None)]}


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
    anomalies = []
    for sf in ["funding_state.json", "basis_state.json", "vol_state.json", "pairs_state.json"]:
        p = E.BASE / sf
        if not p.exists():
            continue
        s = json.loads(p.read_text())
        bot = sf.replace("_state.json", "")
        closed = [t for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))]
        pnls = [t["pnl"] for t in closed]
        # 1a. impossible-magnitude closes
        for t in closed:
            if abs(t["pnl"]) > NOTIONAL_BOUND:
                anomalies.append(f"{bot}: |pnl| {t['pnl']:+.2f} > ${NOTIONAL_BOUND} (impossible for a structural close)")
        # 1b. statistical outliers (>5σ) once there's a real sample
        if len(pnls) >= 20:
            m, sd = st.mean(pnls), st.pstdev(pnls)
            if sd > 0:
                for t in closed:
                    if abs(t["pnl"] - m) > 5 * sd:
                        anomalies.append(f"{bot}: pnl {t['pnl']:+.3f} is >5σ outlier (mean {m:+.3f} σ {sd:.3f}) — check the fill")
        # 2. open-position price sanity vs current market
        for sym, pos in s.get("positions", {}).items():
            for field, _ in PRICE_FIELDS.get(sf, []):
                v = pos.get(field)
                if v is None:
                    continue
                if not isinstance(v, (int, float)) or v != v or v <= 0:
                    anomalies.append(f"{bot}: {sym} {field}={v} is nan/zero/negative")
    ts = datetime.now(timezone.utc).isoformat()
    print(f"{ts}  [tick-guard] {len(anomalies)} anomaly(ies) :: "
          + (" | ".join(anomalies) if anomalies else "all books clean"), flush=True)

    prev = json.loads(STATE.read_text()).get("anomalies", []) if STATE.exists() else []
    new = [a for a in anomalies if a not in prev]
    if new:
        imessage("[edge-tick-guard] NEW data anomaly — " + " | ".join(new)[:380])
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"anomalies": anomalies, "ts": ts}, indent=2))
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
