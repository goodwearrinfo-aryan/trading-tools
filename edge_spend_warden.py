#!/usr/bin/env python3
"""edge-spend-warden — $0, read-only. Free-chain health sentinel for the edge helpers.

edge_analyst + discover run their judgment on the FREE LLM chain. If the strong tiers die
silently the chain falls to the local floor and keeps "working" while the output quietly
degrades (the silence≠success / served_fallback trap). This checks two things:
  1. LIVE — can edge_llm serve a real answer right now, and from which tier (strong vs floor)?
  2. DRIFT — scan recent analyst/discover/discover logs for served_by/fallback markers; a
     rising floor/fallback share = the strong models are gone.
Read-only; flags + recommends, never edits keys (heal-not-kill). iMessage on a NEW degrade.
"""
import json, subprocess, re
from pathlib import Path
from datetime import datetime, timezone
import edge_llm
import edgelib as E

STATE = Path(__file__).resolve().parent / "spendwarden_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"
LOGS = ["/tmp/edge-analyst.log", "/tmp/edge-discover.log"]
FLOOR = {"ollama", "public", "none"}        # weak tiers — a real edge read shouldn't rely on these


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
    # 1. live probe
    text, prov = edge_llm.chat("Reply with exactly: OK", max_tokens=10)
    served = prov.get("served_by") or "none"
    live_ok = bool(text) and not prov.get("served_fallback")
    on_floor = served in FLOOR

    # 2. fallback drift in recent helper output
    floor_hits = strong_hits = 0
    for lg in LOGS:
        p = Path(lg)
        if not p.exists():
            continue
        tail = p.read_text(errors="ignore")[-4000:]
        for m in re.findall(r"served_by=([\w/.-]+)|\[([\w/.-]+) fb=", tail):
            name = (m[0] or m[1] or "").split("/")[0].lower()
            if not name:
                continue
            (floor if name in FLOOR else (lambda *_: None))  # noop
            if name in FLOOR:
                floor_hits += 1
            else:
                strong_hits += 1
    total = floor_hits + strong_hits
    floor_share = floor_hits / total if total else 0.0

    status = "DEGRADED" if (on_floor or not live_ok or floor_share > 0.5) else "HEALTHY"
    ts = datetime.now(timezone.utc).isoformat()
    print(f"{ts}  [spend-warden] chain {status} — live served_by={served} "
          f"fallback={prov.get('served_fallback')} | recent floor-share "
          f"{floor_share:.0%} ({floor_hits}/{total})", flush=True)

    prev = json.loads(STATE.read_text()).get("status", "HEALTHY") if STATE.exists() else "HEALTHY"
    if status == "DEGRADED" and prev != "DEGRADED":
        imessage(f"[edge-spend-warden] free chain DEGRADED — serving from {served} "
                 f"(floor-share {floor_share:.0%}). Edge briefs/judgments now low-trust; "
                 f"check Groq/Cerebras/SambaNova keys or restart ollama.")
    elif status == "HEALTHY" and prev == "DEGRADED":
        imessage("[edge-spend-warden] free chain recovered — strong tier serving again.")
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"status": status, "served_by": served,
                               "floor_share": round(floor_share, 2), "ts": ts}, indent=2))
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
