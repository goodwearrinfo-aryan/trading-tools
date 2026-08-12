#!/usr/bin/env python3
"""edge-watchdog — keyless, $0, deterministic. Keeps the edge-bots fleet ALIVE 24/7.

Checks every edge launchd job's last exit code + each scanner's state-file freshness
(silence ≠ success — a job can exit 0 while its output goes stale). HEALS a stale/failed
job by kickstarting THAT SPECIFIC job — heal-not-kill: explicit single label only, NEVER
a broad pkill/killall. iMessages only on a NEW problem set (dedup — never re-fires the same
alert). Read-only except the single-job kickstart.
"""
import json, subprocess, time
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E

BASE = Path(__file__).resolve().parent
WD_STATE = BASE / "watchdog_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"          # set "" to disable
SCANNERS = {"funding": "funding_state.json", "basis": "basis_state.json",
            "vol": "vol_state.json", "pairs": "pairs_state.json", "xfund": "xfund_state.json"}
ALL_JOBS = ["funding", "basis", "vol", "pairs", "gate", "discover", "analyst",
            "tickguard", "capacity", "spendwarden", "control", "profit", "xfund"]
STALE_S  = 900                                     # 15 min = missed ~3 five-min scans


def uid():
    return subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip()


def launchctl_status():
    try:
        out = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout
    except FileNotFoundError:
        # not on macOS (launchd unavailable) — job exit-code checks are skipped,
        # freshness checks below still run
        return None
    status = {}
    for line in out.splitlines():
        p = line.split("\t")
        if len(p) >= 3 and p[2].startswith("com.aryan.edge-"):
            status[p[2].replace("com.aryan.edge-", "")] = {"pid": p[0], "exit": p[1]}
    return status


def kickstart(name):
    try:
        subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid()}/com.aryan.edge-{name}"],
                       capture_output=True)
    except FileNotFoundError:
        pass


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
    # skipped entirely off macOS — launchd isn't present, so exit-code data doesn't exist
    if status is not None:
        for name in ALL_JOBS:
            st = status.get(name)
            if st is None:
                problems.append(f"{name}:NOT-LOADED")
            elif st["exit"] not in ("0", "-"):
                problems.append(f"{name}:exit{st['exit']}")
                kickstart(name); healed.append(name)

    # 2. scanner freshness (state mtime — a stale file = the job silently stopped producing)
    for name, sf in SCANNERS.items():
        p = BASE / sf
        if not p.exists():
            problems.append(f"{name}:no-state")
        elif now - p.stat().st_mtime > STALE_S:
            mins = (now - p.stat().st_mtime) / 60
            problems.append(f"{name}:STALE{mins:.0f}min")
            if name not in healed:
                kickstart(name); healed.append(name)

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
