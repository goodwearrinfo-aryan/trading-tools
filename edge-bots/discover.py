#!/usr/bin/env python3
"""discover — keyless scanner + free-LLM judge that HUNTS new crypto structural mispricings
and proposes which deserve their own bot.  Paper, $0, read-only.

Three detectors distinct from the 4 existing bots:
  • triangular   — within-venue price inconsistency (X/BTC vs X/USDT ÷ BTC/USDT), net of 3 fees
  • xvenue_funding — same perp, funding-rate SPREAD across binance/bybit/okx = market-neutral carry
  • depeg        — a stablecoin off $1.00 beyond a threshold = mean-reversion lead

HONEST by construction — the project's two hardest rules baked in:
  (1) RECURRENCE is the signal, a one-off is noise. A candidate must PERSIST across
      PERSIST_MIN scans before it's a lead — transient gaps (mark-to-mid mirages) die.
  (2) Free-LLM judgment is COMMENTARY not conviction (candela). The numbers decide; the
      model only proposes a mechanism, provenance-stamped. Default output is "no new edge"
      — the calibrated-venue steady state, not a failure.
iMessages only a NEW persistent lead (dedup). Never trades, never edits a bot.
"""
import json, subprocess
from pathlib import Path
from datetime import datetime, timezone
import edgelib as E
import edge_llm

STATE = E.BASE / "discover_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"
VAULT = Path.home() / "Documents/PolymarketVault/Reports/edge_discover.md"

TRI_X       = ["ETH", "BNB", "SOL", "XRP", "ADA", "LTC", "LINK", "DOT", "AVAX", "TRX"]
XFUND_SYMS  = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "SUI", "TON", "LTC"]
STABLES     = ["USDC/USDT", "FDUSD/USDT", "TUSD/USDT"]
TRI_FEE_BPS = 15.0      # 3 taker legs
XFUND_ANN   = 0.05      # 5% annualized cross-venue funding spread
DEPEG_BPS   = 20.0
PERSIST_MIN = 3         # seen this many scans → a lead (recurrence = signal)


def detect_triangular(b):
    syms = [f"{x}/BTC" for x in TRI_X] + [f"{x}/USDT" for x in TRI_X] + ["BTC/USDT"]
    try:
        ts = b.fetch_tickers(syms)
    except Exception:
        return []
    btc = (ts.get("BTC/USDT") or {}).get("last")
    out = []
    if not btc:
        return out
    for x in TRI_X:
        d = (ts.get(f"{x}/BTC") or {}).get("last")
        q = (ts.get(f"{x}/USDT") or {}).get("last")
        if not d or not q:
            continue
        gap = (d - q / btc) / (q / btc) * 1e4
        if abs(gap) > TRI_FEE_BPS:
            out.append({"pattern": "triangular", "key": f"tri:{x}", "metric": round(gap, 2),
                        "desc": f"{x}/BTC direct vs implied gap {gap:+.1f}bp (> {TRI_FEE_BPS}bp fees)"})
    return out


def detect_xvenue_funding(bp, by, ok):
    out = []
    for x in XFUND_SYMS:
        sym = f"{x}/USDT:USDT"
        frs = {}
        for name, ex in [("binance", bp), ("bybit", by), ("okx", ok)]:
            try:
                frs[name] = ex.fetch_funding_rate(sym)["fundingRate"]
            except Exception:
                pass
        if len(frs) < 2:
            continue
        hi, lo = max(frs, key=frs.get), min(frs, key=frs.get)
        ann = (frs[hi] - frs[lo]) * 3 * 365
        if ann > XFUND_ANN:
            out.append({"pattern": "xvenue_funding", "key": f"xf:{x}", "metric": round(ann * 100, 1),
                        "desc": f"{x} cross-venue funding spread {ann*100:.1f}%/yr — long {lo} / short {hi} perp"})
    return out


def detect_depeg(b):
    out = []
    for s in STABLES:
        try:
            last = b.fetch_ticker(s)["last"]
        except Exception:
            continue
        dev = (last - 1) * 1e4
        if abs(dev) > DEPEG_BPS:
            out.append({"pattern": "depeg", "key": f"peg:{s}", "metric": round(dev, 1),
                        "desc": f"{s} at {last:.4f} ({dev:+.0f}bp off peg) — mean-revert lead"})
    return out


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


def judge(desc):
    text, prov = edge_llm.chat(
        f"Structural-mispricing candidate on crypto: {desc}\n"
        "Is this a BUILDABLE non-predictive structural paper-edge, or noise? Reply one line: "
        "'BUILD: <one-line bot mechanism>' or 'NOISE: <why>'. Remember most gaps are eaten by "
        "fees/slippage and cross-venue legs rarely fill at the quote.",
        system="You are a terse, skeptical quant. Default to NOISE unless the edge clearly clears costs.",
        max_tokens=120)
    weak = (not text) or prov.get("served_fallback")
    served = prov.get("served_model") or prov.get("served_by")
    return (text or "NOISE: free-LLM unavailable"), f"[{served} fb={prov.get('served_fallback')}]", weak


def run():
    b  = E.binance_spot()
    bp = E.binance_perp()
    by = E.exch("bybit")
    ok = E.exch("okx")
    cands = detect_triangular(b) + detect_xvenue_funding(bp, by, ok) + detect_depeg(b)
    seen_now = {c["key"]: c for c in cands}
    ts = datetime.now(timezone.utc).isoformat()

    reg = {}
    if STATE.exists():
        try:
            reg = json.loads(STATE.read_text()).get("registry", {})
        except json.JSONDecodeError:
            reg = {}

    # update persistence registry: +1 if seen this scan, decay otherwise
    for key, c in seen_now.items():
        r = reg.get(key, {"pattern": c["pattern"], "count": 0, "first": ts,
                          "judged": None, "verdict": None, "alerted": False})
        r["count"] += 1
        r["last"] = ts
        r["metric"] = c["metric"]
        r["desc"] = c["desc"]
        reg[key] = r
    for key in list(reg):
        if key not in seen_now:
            reg[key]["count"] -= 1
            if reg[key]["count"] <= 0:
                del reg[key]

    leads = {k: v for k, v in reg.items() if v["count"] >= PERSIST_MIN}

    # judge + alert ONLY new persistent leads (cheap: usually 0–2 LLM calls)
    new_alerts = []
    for key, v in leads.items():
        if not v.get("alerted"):
            verdict, stamp, weak = judge(v["desc"])
            v["judged"], v["verdict"] = ts, verdict
            v["alerted"] = True
            new_alerts.append(f"{v['desc']} → {verdict} {stamp}")

    print(f"{ts}  [discover] scanned: {len(cands)} candidates, "
          f"{len(leads)} persistent lead(s)", flush=True)
    for k, v in leads.items():
        print(f"    LEAD {k} x{v['count']}  {v['desc']}  :: {v.get('verdict','(unjudged)')}", flush=True)
    if not cands:
        print("    no candidates clear the fee wall — calibrated steady state (the honest null)", flush=True)

    if new_alerts:
        imessage("[edge-discover] NEW persistent lead — " + " | ".join(new_alerts)[:400])

    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"registry": reg, "ts": ts}, indent=2))
    tmp.replace(STATE)

    try:
        if VAULT.parent.exists():
            body = "\n".join(f"- **{k}** x{v['count']}: {v['desc']} — {v.get('verdict','(building persistence)')}"
                             for k, v in sorted(reg.items(), key=lambda kv: -kv[1]["count"]))
            VAULT.write_text(f"---\ntype: report\nupdated: {ts}\n---\n\n# Edge discovery\n"
                             f"{len(cands)} candidates, {len(leads)} persistent leads.\n\n{body or '(none)'}\n")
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
