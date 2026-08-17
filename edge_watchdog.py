#!/usr/bin/env python3
"""edge-watchdog — keyless, $0, deterministic. Keeps the edge-bots fleet ALIVE 24/7.

Checks every edge launchd job's last exit code + each scanner's state-file freshness
(silence ≠ success — a job can exit 0 while its output goes stale). HEALS a stale/failed
job by kickstarting THAT SPECIFIC job — heal-not-kill: explicit single label only, NEVER
a broad pkill/killall. iMessages only on a NEW problem set (dedup — never re-fires the same
alert). Read-only except the single-job kickstart.

MULTI-FUNCTIONAL (2026-08-15):
- Tracks multi-timeframe (1h/4h/12h) scanners per bot
- Alerts on timeframe-specific staleness
"""
import json, subprocess, time
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E

BASE = Path(__file__).resolve().parent
WD_STATE = BASE / "watchdog_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"          # set "" to disable

# Multi-timeframe scanners: bot -> list of state files (one per timeframe)
SCANNERS = {
    "funding": ["funding_state_1h.json", "funding_state_4h.json", "funding_state_12h.json", "funding_state_30m.json"],
    "basis":   ["basis_state.json"],
    "vol":     ["vol_state.json"],
    "pairs":   ["pairs_state_1h.json", "pairs_state_4h.json", "pairs_state_12h.json", "pairs_state_30m.json"],
    "xfund":   ["xfund_state_1h.json", "xfund_state_4h.json", "xfund_state_12h.json", "xfund_state_30m.json"],
    "basis_dated": ["basis_dated_state_1h.json", "basis_dated_state_4h.json", "basis_dated_state_12h.json", "basis_dated_state_30m.json"],
    "term_structure": ["term_structure_state_1h.json", "term_structure_state_4h.json", "term_structure_state_12h.json", "term_structure_state_30m.json"],
}

# Legacy single-state files (for backward compat during migration)
LEGACY_SCANNERS = {"funding": "funding_state.json", "basis": "basis_state.json",
                   "vol": "vol_state.json", "pairs": "pairs_state.json", 
                   "xfund": "xfund_state.json", "basis_dated": "basis_dated_state.json",
                   "term_structure": "term_structure_state.json"}

# All launchd job names (new multi-timeframe + legacy)
ALL_JOBS = [
    "funding-1h", "funding-4h", "funding-12h", "funding-30m",
    "pairs-1h", "pairs-4h", "pairs-12h", "pairs-30m",
    "xfund-1h", "xfund-4h", "xfund-12h", "xfund-30m",
    "basis-dated-1h", "basis-dated-4h", "basis-dated-12h", "basis-dated-30m",
    "term-structure-1h", "term-structure-4h", "term-structure-12h", "term-structure-30m",
    "control-1h", "control-4h", "control-12h", "control-30m",
    "basis", "vol", "gate", "discover", "analyst",
    "tickguard", "capacity", "spendwarden", "profit", "profit-monitor", "watchdog", "dashboard"
]
STALE_S  = 900                                     # 15 min = missed ~3 five-min scans


def uid():
    return subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip()


def launchctl_status():
    out = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout
    status = {}
    for line in out.splitlines():
        p = line.split("\t")
        if len(p) >= 3 and p[2].startswith("com.aryan.edge-"):
            status[p[2].replace("com.aryan.edge-", "")] = {"pid": p[0], "exit": p[1]}
    return status


def kickstart(name):
    subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid()}/com.aryan.edge-{name}"],
                   capture_output=True)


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
    now = time.time()
    status = launchctl_status()
    problems, healed = [], []

    # 1. job exit codes (nonzero integer = a real failure; "-" = running/none)
    for name in ALL_JOBS:
        st = status.get(name)
        if st is None:
            problems.append(f"{name}:NOT-LOADED")
        elif st["exit"] not in ("0", "-"):
            problems.append(f"{name}:exit{st['exit']}")
            kickstart(name); healed.append(name)

    # 2. scanner freshness — multi-timeframe
    for bot, state_files in SCANNERS.items():
        any_fresh = False
        for sf in state_files:
            p = BASE / sf
            if p.exists() and now - p.stat().st_mtime <= STALE_S:
                any_fresh = True
                break
        if not any_fresh:
            # Check legacy file as fallback
            legacy = LEGACY_SCANNERS.get(bot)
            if legacy:
                p = BASE / legacy
                if p.exists() and now - p.stat().st_mtime <= STALE_S:
                    any_fresh = True
        
        if not any_fresh:
            problems.append(f"{bot}:STALE_ALL_TFS")
            # Kickstart all timeframes for this bot
            for tf in ["1h", "4h", "12h"]:
                job_name = f"{bot}-{tf}"
                if job_name in ALL_JOBS and job_name not in healed:
                    kickstart(job_name); healed.append(job_name)
        else:
            # Check per-timeframe staleness
            for sf in state_files:
                p = BASE / sf
                if p.exists():
                    mins = (now - p.stat().st_mtime) / 60
                    if mins > STALE_S / 60:
                        problems.append(f"{bot}:{sf}:STALE{mins:.0f}min")

    ts = datetime.now(timezone.utc).isoformat()
    line = (f"{ts}  [watchdog] jobs={len(ALL_JOBS)} problems={len(problems)} "
            f"healed={healed or '-'} :: {', '.join(problems) if problems else 'all healthy'}")
    print(line, flush=True)

    # 3. dedup alert — only when the problem set CHANGES (new trouble, not the same trouble)
    prev = {}
    if WD_STATE.exists():
        try:
            prev = json.loads(WD_STATE.read_text())
        except json.JSONDecodeError:
            prev = {}
    prev_problems = set(prev.get("problems", []))
    now_problems = set(problems)
    if now_problems and now_problems != prev_problems:
        imessage(f"[edge-watchdog] {', '.join(sorted(now_problems))}"
                 + (f" — healed {healed}" if healed else ""))
    elif prev_problems and not now_problems:
        imessage("[edge-watchdog] recovered — all edge jobs healthy")

    tmp = WD_STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"problems": problems, "healed": healed, "ts": ts}, indent=2))
    tmp.replace(WD_STATE)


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