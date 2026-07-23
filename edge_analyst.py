#!/usr/bin/env python3
"""edge-analyst — $0, runs on the FREE LLM chain. Daily honest brief on the edge-bots.

Computes the FACTS deterministically (open/closed, mean P&L, who's closest to n≥30, any
anomaly), then asks the free chain to narrate the single most actionable thing in plain
English. Honest by construction: free-LLM output is COMMENTARY, never conviction (the
candela lesson) — the numbers are truth, the narration is a lead. Provenance-stamped; if
the chain is down or only the weak floor answers, it falls back to the deterministic brief
and says so. Writes the brief to a log + (fail-soft) the vault + an iMessage digest.
"""
import json, subprocess
from pathlib import Path
from datetime import datetime, timezone
import edge_llm
import edgelib as E

BASE = Path(__file__).resolve().parent
IMESSAGE_TARGET = "krisharyan@icloud.com"
VAULT = Path.home() / "Documents/PolymarketVault/Reports/edge_bots_brief.md"
BOTS = [("funding", "funding_state.json"), ("basis", "basis_state.json"),
        ("vol", "vol_state.json"), ("pairs", "pairs_state.json")]


def facts():
    rows, raw = [], {}
    for name, sf in BOTS:
        p = BASE / sf
        if not p.exists():
            rows.append(f"{name}: no state"); continue
        s = json.loads(p.read_text())
        closed = [t for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))]
        n = len(closed)
        pnl = round(sum(t["pnl"] for t in closed), 2)
        opn = len(s.get("positions", {}))
        wr = round(100 * sum(1 for t in closed if t["pnl"] > 0) / n) if n else 0
        rows.append(f"{name}: open={opn} closed={n} (need {max(0,30-n)} more for gate) "
                    f"realized=${pnl} WR={wr}%")
        raw[name] = {"open": opn, "closed": n, "pnl": pnl, "wr": wr}
    gate = ""
    gp = BASE / "gate_state.json"
    if gp.exists():
        try:
            gate = "gate verdicts: " + ", ".join(
                f"{k}={v}" for k, v in json.loads(gp.read_text()).get("verdicts", {}).items())
        except json.JSONDecodeError:
            pass
    # profit monitor: confirmed signals + the closest near-miss (informative silence)
    pp = BASE / "profit_state.json"
    if pp.exists():
        try:
            ps = json.loads(pp.read_text())
            sig = ps.get("signals", [])
            near = "; ".join(f"{k}: {v}" for k, v in ps.get("near", {}).items())
            gate += (f"\nprofit monitor ({ps.get('runs',0)} runs, 6 channels): "
                     + ("SIGNAL → " + " | ".join(sig) if sig else "silent")
                     + (f" | closest: {near}" if near else ""))
        except json.JSONDecodeError:
            pass
    return "\n".join(rows), gate, raw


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


SYSTEM = ("You are a terse, skeptical paper-trading analyst. You are given FACTS about 4 "
          "non-predictive paper crypto bots (funding carry / cross-venue basis / vol-VRP / "
          "stat-arb pairs). Rules: these are HYPOTHESES not edges; a positive paper P&L only "
          "means the premium showed up in-sample. Basis finding nothing is CORRECT, not a "
          "failure. In <=4 sentences: state what's notable, name the SINGLE most actionable "
          "thing, and flag any anomaly. No hype, no buy/sell advice.")


def run():
    fct, gate, raw = facts()
    prompt = f"FACTS (UTC {datetime.now(timezone.utc).isoformat()}):\n{fct}\n{gate}\n\nBrief:"
    text, prov = edge_llm.chat(prompt, system=SYSTEM, max_tokens=400)

    weak = (not text) or prov.get("served_fallback") or prov.get("served_by") in ("none", "ollama", "public")
    if weak:
        # deterministic fallback brief — never pass off a floor/missing answer as a real read
        closest = min(raw.items(), key=lambda kv: max(0, 30 - kv[1]["closed"])) if raw else None
        text = ("Deterministic brief (free LLM weak/unavailable). " +
                (f"Closest to gate: {closest[0]} (closed {closest[1]['closed']}/30). " if closest else "") +
                "All verdicts pending n≥30. Basis flat = expected.")

    served = prov.get("served_model") or prov.get("served_by")
    stamp = f"[served_by={served} fallback={prov.get('served_fallback')}]"
    ts = datetime.now(timezone.utc).isoformat()
    brief = f"EDGE-BOTS BRIEF {ts}\n{fct}\n{gate}\n\n{text}\n{stamp}"
    print(brief, flush=True)

    imessage(f"[edge-brief] {text}")
    try:
        if VAULT.parent.exists():
            VAULT.write_text(f"---\ntype: report\nupdated: {ts}\n---\n\n{brief}\n")
    except Exception:
        pass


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
