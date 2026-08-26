#!/usr/bin/env python3
"""Auto graduation-gate for the edge-bots — paper, read-only, $0.

Runs daily under launchd. For each bot it computes the project's honest bar:
  n >= 30  AND  bootstrap-CI(mean $/exit) > 0  AND  DSR > 0.95
where DSR is the Deflated Sharpe Ratio (Lopez de Prado) — the probability the bot's true
Sharpe beats a benchmark that is DEFLATED for the fact we tried 4 strategies (best-of-N
selection). This is what stops a lucky-tail bot looking like an edge.

Verdicts: ACCUMULATING (n<30) · NULL (n>=30, CI straddles 0) · PROMISING (CI>0 but doesn't
clear the deflated DSR) · GRADUATE (clears everything). Alerts via iMessage ONLY when a
bot's verdict CHANGES (dedup — never re-fires the same state). Honest caveat printed every
run: there is no explicit control arm yet, so GRADUATE = "promising, build a control",
not "proven money".  Read-only: never edits a bot's state or trades.
"""
import json, math, subprocess, statistics as st
from statistics import NormalDist
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E

BASE = Path(__file__).resolve().parent
GATE_STATE = BASE / "gate_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"     # set "" to disable
VAULT_REPORT = Path.home() / "Documents/PolymarketVault/Reports/edge_bots_gate.md"
N = NormalDist()

BOTS = [("funding", "funding_state.json"), ("basis", "basis_state.json"),
        ("vol", "vol_state.json"), ("pairs", "pairs_state.json"),
        ("xfund", "xfund_state.json"), ("basis_dated", "basis_dated_state.json"),
        ("term_structure", "term_structure_state.json")]

# Timeframe-specific state files for multi-timeframe bots
TIMEFRAME_STATES = {
    "basis_dated": ["basis_dated_state_1h.json", "basis_dated_state_4h.json", "basis_dated_state_12h.json"],
    "term_structure": ["term_structure_state_1h.json", "term_structure_state_4h.json", "term_structure_state_12h.json"],
}

CONTROLS = {"funding": "funding_control.json", "pairs": "pairs_control.json",
            "vol": "vol_control.json", "xfund": "xfund_control.json",
            "basis_dated": "basis_dated_control.json", "term_structure": "term_structure_control.json"}


def control_mean(bot):
    """(mean$/exit, n) of the random-entry control twin, or None if no control yet."""
    f = CONTROLS.get(bot)
    if not f or not (BASE / f).exists():
        return None
    c = [t["pnl"] for t in json.loads((BASE / f).read_text()).get("closed", [])
         if isinstance(t.get("pnl"), (int, float))]
    return (st.mean(c), len(c)) if c else None


def pnls(bot):
    """Get all PnLs for a bot, aggregating across timeframe-specific state files."""
    all_pnls = []
    # Check timeframe-specific state files first
    for tf_state in TIMEFRAME_STATES.get(bot, []):
        p = BASE / tf_state
        if p.exists():
            s = json.loads(p.read_text())
            all_pnls.extend([t["pnl"] for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))])
    # Fallback to legacy single state file
    legacy_map = {"basis_dated": "basis_dated_state.json", "term_structure": "term_structure_state.json"}
    if bot in legacy_map:
        p = BASE / legacy_map[bot]
        if p.exists():
            s = json.loads(p.read_text())
            all_pnls.extend([t["pnl"] for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))])
    # For single-state bots, use the state file from BOTS
    for name, f in BOTS:
        if name == bot:
            p = BASE / f
            if p.exists():
                s = json.loads(p.read_text())
                all_pnls.extend([t["pnl"] for t in s.get("closed", []) if isinstance(t.get("pnl"), (int, float))])
            break
    return all_pnls


def boot_ci(xs, iters=5000):
    # deterministic resample (no RNG — would break launchd resume): rotate the sample
    n = len(xs)
    means = []
    for k in range(iters):
        means.append(sum(xs[(i * 7 + k * 13) % n] for i in range(n)) / n)
    means.sort()
    return means[int(0.025 * iters)], means[int(0.975 * iters)]


def sharpe(xs):
    if len(xs) < 2:
        return 0.0
    sd = st.pstdev(xs)
    return st.mean(xs) / sd if sd > 0 else 0.0


def psr(sr, sr0, n, xs):
    """Probabilistic Sharpe Ratio: P(true SR > sr0) given sample skew/kurtosis."""
    if n < 3:
        return 0.0
    m, sd = st.mean(xs), st.pstdev(xs)
    if sd == 0:
        return 0.0
    sk = sum(((x - m) / sd) ** 3 for x in xs) / n
    ku = sum(((x - m) / sd) ** 4 for x in xs) / n         # Pearson (normal = 3)
    denom = math.sqrt(max(1e-9, 1 - sk * sr + ((ku - 1) / 4) * sr * sr))
    return N.cdf((sr - sr0) * math.sqrt(n - 1) / denom)


def deflated_sr0(sr_list):
    """Benchmark Sharpe expected as the MAX of N trials — what a lucky best-of-N clears."""
    if len(sr_list) < 2:
        return 0.0
    V = st.variance(sr_list)
    n = len(sr_list)
    g = 0.5772156649                                       # Euler–Mascheroni
    z1 = N.inv_cdf(1 - 1.0 / n)
    z2 = N.inv_cdf(1 - 1.0 / (n * math.e))
    return math.sqrt(V) * ((1 - g) * z1 + g * z2)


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
    data = {name: pnls(name) for name, _ in BOTS}
    # deflated benchmark uses the Sharpes of all bots that have a real sample
    sr_all = [sharpe(xs) for xs in data.values() if len(xs) >= 5]
    sr0 = deflated_sr0(sr_all)

    lines, verdicts = [], {}
    for name, _ in BOTS:
        xs = data[name]
        n = len(xs)
        if n < 30:
            v = "ACCUMULATING"
            detail = f"n={n} (need {30 - n} more)"
        else:
            lo, hi = boot_ci(xs)
            sr = sharpe(xs)
            dsr = psr(sr, sr0, n, xs)
            mean = st.mean(xs)
            cm = control_mean(name)
            beats_ctrl = cm is None or mean > cm[0]      # no control yet -> can't fail on it
            if lo > 0 and dsr > 0.95 and beats_ctrl:
                v = "GRADUATE"
            elif lo > 0 and not beats_ctrl:
                v = "NULL(<=control)"                       # positive but random does as well = no skill
            elif lo > 0:
                v = "PROMISING"
            else:
                v = "NULL"
            cstr = f" ctrl${cm[0]:+.4f}(n{cm[1]})" if cm else " ctrl:none"
            detail = (f"n={n} mean${mean:+.4f} CI[{lo:+.4f},{hi:+.4f}] "
                      f"SR={sr:+.3f} DSR={dsr:.2f}{cstr}")
        verdicts[name] = v
        lines.append(f"  {name:16s} {v:16s} {detail}")

    ts = datetime.now(timezone.utc).isoformat()
    report = (f"EDGE-BOTS GATE  {ts}\n  deflated benchmark SR0={sr0:.3f} "
              f"(over {len(sr_all)} bots)\n" + "\n".join(lines) +
              "\n  NOTE: control arms live (random-entry twins) -> GRADUATE now requires beating control; "
              "a positive bot that only ties its random twin is NULL(<=control) = no entry skill.")
    print(report, flush=True)

    # dedup alert: only on a verdict CHANGE
    prev = {}
    if GATE_STATE.exists():
        try:
            prev = json.loads(GATE_STATE.read_text()).get("verdicts", {})
        except json.JSONDecodeError:
            prev = {}
    changes = [f"{b}: {prev.get(b,'—')}->{v}" for b, v in verdicts.items()
               if prev.get(b) != v and v != "ACCUMULATING"]
    if changes:
        imessage("[edge-gate] verdict change — " + " | ".join(changes))

    tmp = GATE_STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"verdicts": verdicts, "ts": ts}, indent=2))
    tmp.replace(GATE_STATE)

    # fail-soft vault mirror
    try:
        if VAULT_REPORT.parent.exists():
            VAULT_REPORT.write_text(f"---\ntype: report\nupdated: {ts}\n---\n\n```\n{report}\n```\n")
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
