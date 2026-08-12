#!/usr/bin/env python3
"""Print one line per bot/control state file so a workflow run SHOWS what it did.

Without this a run is invisible: the bots write JSON and print nothing, so a feed
outage looks identical to a quiet market — which is how 155 scans of zero trades
stayed green. Exits 0 always (reporting must never fail a run); it flags problems
in the text and in the job summary instead.
"""
import json, glob, os, sys

# Bots that deliberately log a signal without taking a position. Warning on these trains
# you to ignore warnings, which is worse than not having them.
SIGNAL_ONLY = {"vol_state.json"}

rows, problems = [], []
for f in sorted(glob.glob("*_control.json") + glob.glob("*_state.json")):
    try:
        d = json.load(open(f))
    except Exception as e:
        problems.append(f"{f}: unreadable ({type(e).__name__})"); continue
    scans = d.get("scans", 0)
    op = len(d.get("positions", {}) or {})
    cl = len(d.get("closed", []) or [])
    eq = d.get("equity")
    err = d.get("last_error")
    fails = d.get("feed_fail_scans", 0)
    ven = d.get("venues")
    rows.append(f"{f:<26} scans={scans:<6} open={op:<4} closed={cl:<5} equity={eq}"
                + (f"  venues={','.join(ven)}" if ven else ""))
    if err:
        problems.append(f"{f}: FEED DOWN — {err}")
    elif f in SIGNAL_ONLY:
        pass          # by design: logs a signal, never opens — zero is CORRECT here
    elif scans >= 20 and op == 0 and cl == 0:
        problems.append(f"{f}: {scans} scans, still ZERO positions — entries never fire")
    if fails:
        problems.append(f"{f}: {fails} scans lost to feed failures")

print("\n".join(rows) if rows else "no state files found")

# Which venues does THIS host actually reach? The bots' zero-position mystery was a
# reachability problem, so make reachability a first-class, visible fact.
try:
    import edgelib as E
    live = E.live_venues(need=("fetchFundingRates",), minimum=1)
    print(f"\nlive perp venues here: {live or 'NONE'}")
    if len(live) < 2:
        problems.append(f"only {len(live)} reachable venue(s) — cross-venue strategies cannot run")
    for e in E.FEED_ERRORS:
        problems.append(f"feed: {e}")
except Exception as e:
    print(f"venue probe failed: {type(e).__name__}: {e}")
for p in problems:
    print(f"::warning::{p}")

summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a") as fh:
        fh.write("## edge-bots state\n\n```\n" + "\n".join(rows) + "\n```\n")
        if problems:
            fh.write("\n**Problems**\n\n" + "\n".join(f"- {p}" for p in problems) + "\n")
        else:
            fh.write("\nAll feeds healthy.\n")
sys.exit(0)
