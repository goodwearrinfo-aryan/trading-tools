#!/usr/bin/env python3
"""profit_monitor — multi-channel IN, precise OUT.  Paper, keyless, $0.

Watches MANY profit channels at once and stays SILENT unless a genuinely EXECUTABLE,
net-positive, depth-backed, PERSISTENT opportunity appears — no null spam, real math.

Channels (each does its own executable math + depth check; all share one persistence gate):
  1. funding_arb   — cross-venue perp funding differential, delta-neutral (short hi / long lo).
  2. triangular    — within-venue 3-leg price inconsistency (X/USDT · X/BTC · BTC/USDT), atomic.
  3. stable_depeg  — a stablecoin off $1 beyond round-trip fees (mean-revert capture).
  4. xspot         — same spot asset priced apart across venues beyond fees (needs inventory).
  5. graduated     — a live bot that beats its control + clears the gate.

Precision (all required): net-positive after real taker fees · depth ≥ MIN_DEPTH on every
leg · persists ≥ PERSIST_MIN scans (no flashes). Alerts multi-channel (iMessage + WhatsApp).
"""
import json, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone
import ccxt
import edgelib as E

STATE = E.BASE / "profit_state.json"
IMESSAGE_TARGET = "krisharyan@icloud.com"
UNIV = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "LTC",
        "DOT", "NEAR", "UNI", "ATOM", "FIL", "TRX", "APT", "ARB", "OP", "INJ",
        "SUI", "AAVE", "ETC", "XLM", "ALGO"]
TRI_X   = ["ETH", "BNB", "SOL", "XRP", "LTC", "LINK", "ADA", "DOT", "AVAX", "ETC", "XLM", "TRX"]
STABLES = ["USDC/USDT", "FDUSD/USDT", "TUSD/USDT"]
VENUES  = {"binance": E.FEES["binance"], "bybit": E.FEES["bybit"], "okx": E.FEES["okx"]}
NOTIONAL, MIN_DEPTH, MAX_HOLD_D, MIN_ANN, PERSIST_MIN = 1000.0, 5000.0, 3.0, 0.10, 3
MIN_NET = 0.0010    # gap-capture channels must net ≥10bp — below that is fee-wall noise, not profit
MIN_BASIS_ANN = 0.05  # dated cash&carry must net ≥5%/yr — below that isn't worth locking capital


def perp(x): return f"{x}/USDT:USDT"
def spot(x): return f"{x}/USDT"

LAST_NEAR = {}   # channel → best sub-threshold candidate this scan (makes "silent" informative)


def book_depth(ex, sym):
    try:
        ob = ex.fetch_order_book(sym, limit=5)               # index, not unpack (OKX = 3-elem rows)
        bd = sum(b[0] * b[1] for b in ob["bids"][:5]) if ob.get("bids") else 0.0
        ad = sum(a[0] * a[1] for a in ob["asks"][:5]) if ob.get("asks") else 0.0
        return min(bd, ad)
    except Exception:
        return 0.0


def imessage(msg):
    if E.in_github_actions():
        E.gh_notify(msg)
        return
    if not IMESSAGE_TARGET:
        return
    try:
        m = msg.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e",
                        f'tell application "Messages" to send "{m}" to buddy "{IMESSAGE_TARGET}"'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def whatsapp(msg):
    try:
        wa = Path.home() / "Documents/polymarket/wa_alert.py"
        if wa.exists():
            subprocess.run([sys.executable, str(wa), msg], capture_output=True, timeout=15)
    except Exception:
        pass


# ── channel 1: cross-venue funding arb ────────────────────────────────────────
def funding_arb(v):
    ex = {k: E.exch(k) for k in VENUES}; ex["binance"] = E.binance_perp()
    cands = []
    for x in UNIV:
        frs = {}
        for k in VENUES:
            try: frs[k] = ex[k].fetch_funding_rate(perp(x))["fundingRate"]
            except Exception: pass
        if len(frs) < 2: continue
        hi, lo = max(frs, key=frs.get), min(frs, key=frs.get)
        ann = (frs[hi] - frs[lo]) * 3 * 365
        if ann > MIN_ANN: cands.append((x, hi, lo, frs[hi] - frs[lo], ann))
    hits, near = [], None
    for x, hi, lo, d8, ann in sorted(cands, key=lambda c: -c[4]):
        fee = (VENUES[hi] + VENUES[lo]) * 2 * NOTIONAL
        per_day = d8 * 3 * NOTIONAL
        be = fee / per_day if per_day > 0 else 1e9
        dep = min(book_depth(ex[hi], perp(x)), book_depth(ex[lo], perp(x)))
        ok = be <= MAX_HOLD_D and dep >= MIN_DEPTH
        if v: print(f"    [fund] {x:6s} {ann*100:5.1f}%/yr short {hi}/long {lo} be {be:.1f}d dep ${dep/1e3:.0f}k {'✅' if ok else '—'}")
        if ok:
            hits.append({"key": f"fund:{x}", "desc": f"FUNDING-ARB {x} {ann*100:.0f}%/yr short {hi}/long {lo} (be {be:.1f}d, ${dep/1e3:.0f}k)"})
        elif near is None:        # candidates are sorted by ann desc → first miss = strongest near-miss
            fail = "depth" if dep < MIN_DEPTH else "breakeven"
            near = f"{x} {ann*100:.0f}%/yr be {be:.1f}d ${dep/1e3:.0f}k — fails {fail}"
    LAST_NEAR["funding"] = near
    return hits


# ── channel 2: triangular arb (within binance spot, atomic) ───────────────────
def triangular(v):
    b = E.binance_spot()
    syms = [spot(x) for x in TRI_X] + [f"{x}/BTC" for x in TRI_X] + ["BTC/USDT"]
    try: ts = b.fetch_tickers(syms)
    except Exception: return []
    def ba(s):
        t = ts.get(s) or {}; return t.get("bid"), t.get("ask")
    bt_b, bt_a = ba("BTC/USDT")
    hits = []
    if not bt_b or not bt_a: return hits
    for x in TRI_X:
        xu_b, xu_a = ba(spot(x)); xb_b, xb_a = ba(f"{x}/BTC")
        if not all([xu_b, xu_a, xb_b, xb_a]): continue
        f = (1 - VENUES["binance"]) ** 3
        # fwd: USDT→X(ask)→BTC(bid)→USDT(bid)
        fwd = (1 / xu_a) * xb_b * bt_b * f - 1
        # rev: USDT→BTC(ask)→X(ask)→USDT(bid)
        rev = (1 / bt_a) * (1 / xb_a) * xu_b * f - 1
        edge = max(fwd, rev)
        if edge > MIN_NET:
            dep = min(book_depth(b, spot(x)), book_depth(b, f"{x}/BTC"), book_depth(b, "BTC/USDT"))
            ok = dep >= MIN_DEPTH
            if v: print(f"    [tri]  {x:6s} edge {edge*1e4:+.1f}bp dep ${dep/1e3:.0f}k {'✅' if ok else '—'}")
            if ok: hits.append({"key": f"tri:{x}", "desc": f"TRIANGULAR {x} {edge*1e4:.1f}bp net (${dep/1e3:.0f}k)"})
    return hits


# ── channel 3: stablecoin depeg (mean-revert capture) ─────────────────────────
def stable_depeg(v):
    b = E.binance_spot()
    try: ts = b.fetch_tickers(STABLES)
    except Exception: return []
    hits = []
    rt_fee = 2 * VENUES["binance"]
    for s in STABLES:
        t = ts.get(s) or {}; bid, ask = t.get("bid"), t.get("ask")
        if not bid or not ask: continue
        # below peg: buy at ask, revert to ~1 → gain (1-ask); above: sell at bid → (bid-1)
        gain = max((1 - ask), (bid - 1))
        net = gain - rt_fee
        if net > MIN_NET:
            dep = book_depth(b, s)
            ok = dep >= MIN_DEPTH
            if v: print(f"    [peg]  {s:11s} net {net*1e4:+.1f}bp dep ${dep/1e3:.0f}k {'✅' if ok else '—'}")
            if ok: hits.append({"key": f"peg:{s}", "desc": f"DEPEG {s} {net*1e4:.1f}bp net-revert (${dep/1e3:.0f}k)"})
    return hits


# ── channel 4: cross-venue spot price arb (needs inventory both venues) ───────
def xspot(v):
    ex = {k: E.exch(k) for k in VENUES}
    tk = {}
    for k in VENUES:
        try: tk[k] = ex[k].fetch_tickers([spot(x) for x in UNIV])
        except Exception: tk[k] = {}
    hits = []
    for x in UNIV:
        q = {}
        for k in VENUES:
            t = (tk[k].get(spot(x)) or {})
            if t.get("bid") and t.get("ask"): q[k] = (t["bid"], t["ask"])
        if len(q) < 2: continue
        buy = min(q, key=lambda k: q[k][1]); sell = max(q, key=lambda k: q[k][0])
        ask, bid = q[buy][1], q[sell][0]
        edge = (bid - ask) / ((bid + ask) / 2) - (VENUES[buy] + VENUES[sell])
        if edge > MIN_NET and buy != sell:
            dep = min(book_depth(ex[buy], spot(x)), book_depth(ex[sell], spot(x)))
            ok = dep >= MIN_DEPTH
            if v: print(f"    [xspot]{x:6s} {edge*1e4:+.1f}bp buy {buy}/sell {sell} dep ${dep/1e3:.0f}k {'✅' if ok else '—'}")
            if ok: hits.append({"key": f"xspot:{x}", "desc": f"XSPOT {x} {edge*1e4:.1f}bp buy {buy}/sell {sell} (${dep/1e3:.0f}k, needs inventory)"})
    return hits


# ── channel 6: dated-futures basis (cash & carry, definite expiry) ────────────
_DELIVERY = None
def dated_basis(v):
    global _DELIVERY
    if _DELIVERY is None:
        try:
            _DELIVERY = ccxt.binance({"options": {"defaultType": "delivery"}, "enableRateLimit": True})
            _DELIVERY.load_markets()
        except Exception:
            _DELIVERY = False
    if not _DELIVERY:
        return []
    dm, bs = _DELIVERY, E.binance_spot()
    now, hits = E.now_ts(), []
    for ccy in ("BTC", "ETH"):
        sp = (bs.fetch_ticker(spot(ccy)) or {}).get("last")
        if not sp:
            continue
        for s, m in dm.markets.items():
            if not (m.get("future") and m.get("base") == ccy and m.get("expiry")
                    and f"{ccy}/USDT:USDT-" in s):
                continue
            days = (m["expiry"] / 1000 - now) / 86400
            if not (20 < days < 220):
                continue
            try:
                fut = dm.fetch_ticker(s).get("last")
            except Exception:
                continue
            if not fut:
                continue
            gross = (fut - sp) / sp                       # captured if held to settlement
            net = gross - 3 * VENUES["binance"]           # long spot + short fut + close
            net_ann = net * 365 / days
            ok = net_ann > MIN_BASIS_ANN
            if ok:
                dep = min(book_depth(bs, spot(ccy)), book_depth(dm, s))
                ok = dep >= MIN_DEPTH
            if v: print(f"    [basis]{ccy} {days:4.0f}d gross {gross*365/days*100:+5.1f}%/yr net {net_ann*100:+5.1f}%/yr {'✅' if ok else '—'}")
            if ok:
                hits.append({"key": f"basis:{ccy}", "desc": f"DATED-BASIS {ccy} {net_ann*100:.1f}%/yr net cash&carry {int(days)}d (${dep/1e3:.0f}k)"})
    return hits


def graduated_bots():
    p = E.BASE / "gate_state.json"
    if not p.exists(): return []
    v = json.loads(p.read_text()).get("verdicts", {})
    return [{"key": f"grad:{b}", "desc": f"GRADUATED {b} — beats control + gate"}
            for b, ver in v.items() if ver == "GRADUATE"]


def run(verbose=False):
    if verbose: print("  multi-channel precision scan:")
    hits = []
    for ch in (funding_arb, triangular, stable_depeg, xspot, dated_basis):
        try: hits += ch(verbose)
        except Exception as e:
            if verbose: print(f"    {ch.__name__} ERROR {type(e).__name__}")
    hits += graduated_bots()
    ts = datetime.now(timezone.utc).isoformat()

    prev_state = json.loads(STATE.read_text()) if STATE.exists() else {}
    reg = prev_state.get("persist", {})
    seen = {h["key"] for h in hits}
    for h in hits: reg[h["key"]] = reg.get(h["key"], 0) + 1
    for k in list(reg):
        if k not in seen:
            reg[k] -= 1
            if reg[k] <= 0: del reg[k]

    signals = [f"{h['desc']} [held {reg.get(h['key'],0)}x]" for h in hits
               if reg.get(h["key"], 0) >= PERSIST_MIN or h["key"].startswith("grad:")]
    pending = [f"{h['key']}({reg.get(h['key'],0)}/{PERSIST_MIN})" for h in hits
               if reg.get(h["key"], 0) < PERSIST_MIN and not h["key"].startswith("grad:")]
    print(f"{ts}  [profit] {len(signals)} PRECISE signal(s) "
          + ("→ " + " | ".join(signals) if signals else ":: none confirmed (silent)")
          + (f"  | building: {', '.join(pending)}" if pending else ""), flush=True)

    # base-rate tracker: learn which channels ever clear / confirm, over all runs
    runs = prev_state.get("runs", 0) + 1
    stats = prev_state.get("stats", {})
    confirmed_keys = {h["key"] for h in hits
                      if reg.get(h["key"], 0) >= PERSIST_MIN or h["key"].startswith("grad")}
    for h in hits:
        ch = h["key"].split(":")[0]
        s_ = stats.setdefault(ch, {"cleared": 0, "confirmed": 0})
        s_["cleared"] += 1
        if h["key"] in confirmed_keys:
            s_["confirmed"] += 1

    new = [s for s in signals if s not in prev_state.get("signals", [])]
    if new:
        msg = "[PROFIT] " + " | ".join(new)[:400]
        imessage(msg); whatsapp(msg)
        try:                                          # persistent, reviewable history of real signals
            with open(E.BASE / "profit_history.jsonl", "a") as f:
                for s in new:
                    f.write(json.dumps({"ts": ts, "signal": s}) + "\n")
        except Exception:
            pass

    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"signals": signals, "persist": reg, "ts": ts,
                               "runs": runs, "stats": stats,
                               "near": {k: v for k, v in LAST_NEAR.items() if v}}, indent=2))
    tmp.replace(STATE)

    # fail-soft vault base-rate mirror
    try:
        vp = Path.home() / "Documents/PolymarketVault/Reports/edge_profit.md"
        if vp.parent.exists():
            rows = "\n".join(f"- **{c}**: cleared {v['cleared']}× · confirmed {v['confirmed']}×"
                             for c, v in sorted(stats.items())) or "- (no channel has cleared yet)"
            vp.write_text(f"---\ntype: report\nupdated: {ts}\n---\n\n# Profit monitor base-rates\n"
                          f"{runs} runs · 6 channels · currently {len(signals)} confirmed signal(s)\n\n{rows}\n")
    except Exception:
        pass


def show_stats():
    s = json.loads(STATE.read_text()) if STATE.exists() else {}
    print(f"profit monitor — {s.get('runs', 0)} runs, channel base-rates:")
    stats = s.get("stats", {})
    if not stats:
        print("  (no channel has cleared a gate yet — the honest steady state on calibrated markets)")
    for c, v in sorted(stats.items(), key=lambda kv: -kv[1]["confirmed"]):
        print(f"  {c:10s} cleared {v['cleared']:5d}×   confirmed {v['confirmed']:5d}×")
    h = E.BASE / "profit_history.jsonl"
    n = sum(1 for _ in open(h)) if h.exists() else 0
    print(f"  confirmed-signal history: {n} record(s) in profit_history.jsonl")


if __name__ == "__main__":
    import errno as _errno
    try:
        if "--stats" in sys.argv:
            show_stats()
        else:
            run(verbose="--verbose" in sys.argv or "-v" in sys.argv)
    except OSError as _e:
        # Degrade on the iCloud CloudDocs sync lock (EDEADLK / errno 11): a sustained
        # lock can raise mid-cycle. Skipping ONE cycle (exit 0) is correct — the next
        # run is clean once sync settles — matching the same fallback already used by
        # the other edge-bots scripts (edge_tick_guard.py etc). Any OTHER error still
        # crashes loudly.
        if getattr(_e, "errno", None) == _errno.EDEADLK:
            sys.stderr.write("degraded: iCloud sync lock (EDEADLK); skipped this cycle, exit 0\n")
            sys.exit(0)
        raise
