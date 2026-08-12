#!/usr/bin/env python3
"""xfund_arb_bot — cross-venue funding ARBITRAGE.  Paper, keyless, $0.  NON-PREDICTIVE.

The most-promising structural lead in the whole fleet (the profit monitor's persistent
near-miss: ARB ~25%/yr, real depth, failing breakeven only by a hair). This bot actually
TRADES it to find out if it's net-profitable over time:

  long the LOW-funding venue perp + short the HIGH-funding venue perp → delta-neutral
  (both track the same index), collect (f_hi − f_lo) every 8h funding interval.

HONEST design — every way it can lose is modeled:
  • capacity: only enters when BOTH legs have ≥$25k top-of-book depth (thin alts are fiction).
  • fee wall: P&L is net of 4 taker fees (entry+exit on 2 venues ≈ 0.22%); the differential
    must out-accrue that → multi-day holds.
  • reversal: exits if the differential decays below a floor OR FLIPS sign (carry reversed).
  • inter-venue basis: the two perps can drift apart intraday — tracked as residual P&L.
The real question it answers over hours/days: does the differential PERSIST long enough to
clear fees? Default expectation: thin and competed, but it's the one lead worth the test.
"""
import edgelib as E

STATE = E.BASE / "xfund_state.json"
VENUES = ["binance", "bybit", "okx"]
FEE = {"binance": 0.0005, "bybit": 0.0006, "okx": 0.0005}
UNIV = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "AVAX", "LINK", "LTC",
        "ARB", "OP", "APT", "INJ", "FIL", "DOT", "NEAR", "UNI"]
ENTER_ANN = 0.10      # enter when the cross-venue differential > 10%/yr
ENTER_PERSIST = 3     # ...AND it has held that for ≥3 scans (~15min) — don't chase a transient
                      # spike that reverts in an hour (the INJ −$0.25 fee-loss lesson)
EXIT_ANN  = 0.04      # exit when it decays below 4%/yr
MIN_DEPTH = 10000.0   # ≥$10k top-of-book on BOTH legs (real-but-borderline ok, to TEST;
                      # $0–4k thin alts still excluded — those are fiction)
NOTIONAL  = 100.0
MAX_OPEN  = 15
MAX_HOLD_H = 240      # 10-day cap

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "diff_collected": 0.0, "scans": 0}


def perp(x): return f"{x}/USDT:USDT"


def depth(ex, sym):
    try:
        ob = ex.fetch_order_book(sym, limit=5)
        b = sum(r[0] * r[1] for r in ob["bids"][:5]) if ob.get("bids") else 0.0
        a = sum(r[0] * r[1] for r in ob["asks"][:5]) if ob.get("asks") else 0.0
        return min(a, b)
    except Exception:
        return 0.0


_BINANCE_IV = None
def binance_intervals(bp):
    """{SYMBOL: funding-interval-hours} for the Binance perps that deviate from 8h."""
    global _BINANCE_IV
    if _BINANCE_IV is None:
        try:
            _BINANCE_IV = {i["symbol"]: int(i.get("fundingIntervalHours", 8))
                           for i in bp.fapiPublicGetFundingInfo()}
        except Exception:
            _BINANCE_IV = {}
    return _BINANCE_IV


def scan():
    s = E.load_state(STATE, DEFAULT)
    s["scans"] += 1
    venues = E.live_venues(need=("fetchFundingRates",), minimum=2) or []
    if not venues:
        s["last_error"] = f"{E.now_iso()} only <2 live venues — cross-venue funding arb cannot run here"
        s["feed_fail_scans"] = s.get("feed_fail_scans", 0) + 1
        E.save_state(STATE, s); return s
    s.pop("last_error", None); s["venues"] = venues
    ex = {v: E.exch(v) for v in venues}
    # Binance-only endpoint, and Binance is not reachable from every host. When it is
    # absent the map is simply empty and every symbol falls back to the 8h default —
    # a KeyError here would kill the whole scan for a non-essential refinement.
    biv = binance_intervals(ex["binance"]) if "binance" in ex else {}
    opened = closed = 0

    bulk = {}                                # 3 bulk pulls (~6s) instead of ~60 per-symbol calls
    for v in venues:
        try:
            bulk[v] = ex[v].fetch_funding_rates()
        except Exception:
            bulk[v] = {}

    def funding_ann(v, x):
        """ANNUALIZED funding rate (interval-correct) from the bulk pull, or None."""
        fr = bulk[v].get(perp(x))
        if not fr:
            return None
        rate = fr.get("fundingRate")
        if rate is None:
            return None
        if v == "binance":
            iv = biv.get(f"{x}USDT", 8)
        else:
            s_iv = fr.get("interval")
            iv = int(s_iv[:-1]) if isinstance(s_iv, str) and s_iv.endswith("h") else 8
        return rate * (8760.0 / iv)          # rate/interval × intervals-per-year
    def price(v, x):
        try:
            return ex[v].fetch_ticker(perp(x))["last"]
        except Exception:
            return None

    # ── manage open carries ──────────────────────────────────────────────────
    for x in list(s["positions"]):
        pos = s["positions"][x]
        f_hi, f_lo = funding_ann(pos["hi"], x), funding_ann(pos["lo"], x)
        p_hi, p_lo = price(pos["hi"], x), price(pos["lo"], x)
        if None in (f_hi, f_lo, p_hi, p_lo):
            continue
        ann = f_hi - f_lo                         # annualized differential (interval-correct, signed)
        elapsed_h = max(0.0, (E.now_ts() - pos["last_ts"]) / 3600.0)
        pos["collected"] += ann * NOTIONAL * (elapsed_h / 8760.0)  # pro-rated annual differential
        pos["last_ts"] = E.now_ts()
        held_h = (E.now_ts() - pos["t0"]) / 3600.0
        flipped = ann < 0                         # differential reversed → carry now loses
        if ann <= EXIT_ANN or flipped or held_h >= MAX_HOLD_H:
            reason = "flip" if flipped else ("decay" if ann <= EXIT_ANN else "maxhold")
            # inter-venue basis: long lo-perp + short hi-perp residual
            basis = NOTIONAL * ((p_lo / pos["plo0"] - 1) - (p_hi / pos["phi0"] - 1))
            fees = (FEE[pos["hi"]] + FEE[pos["lo"]]) * 2 * NOTIONAL
            pnl = pos["collected"] + basis - fees
            s["equity"] += pnl
            s["diff_collected"] += pos["collected"]
            s["closed"].append({"sym": x, "hi": pos["hi"], "lo": pos["lo"], "reason": reason,
                                 "ann_entry": round(pos["ann0"], 3), "collected": round(pos["collected"], 4),
                                 "basis": round(basis, 4), "fees": round(fees, 4), "pnl": round(pnl, 4),
                                 "held_h": round(held_h, 1), "ts": E.now_iso()})
            del s["positions"][x]
            closed += 1
            E.log("xfund", f"CLOSE {x} [{reason}] collected={pos['collected']:+.3f} pnl={pnl:+.3f} eq={s['equity']:.2f}")

    # ── scan for new carries (entry-persistence gate: skip transient spikes) ──
    cand = s.get("candidates", {})
    qualifying = set()
    for x in UNIV:
        if x in s["positions"]:
            continue
        frs = {v: funding_ann(v, x) for v in venues}
        frs = {v: f for v, f in frs.items() if f is not None}
        if len(frs) < 2:
            continue
        hi, lo = max(frs, key=frs.get), min(frs, key=frs.get)
        ann = frs[hi] - frs[lo]                   # already annualized + interval-correct
        if ann <= ENTER_ANN:
            continue
        qualifying.add(x)
        cand[x] = cand.get(x, 0) + 1
        if cand[x] < ENTER_PERSIST or len(s["positions"]) >= MAX_OPEN:
            continue                              # transient (or at cap) — wait for persistence
        if depth(ex[hi], perp(x)) < MIN_DEPTH or depth(ex[lo], perp(x)) < MIN_DEPTH:
            continue                              # capacity gate — uncapturable
        p_hi, p_lo = price(hi, x), price(lo, x)
        if None in (p_hi, p_lo):
            continue
        s["positions"][x] = {"hi": hi, "lo": lo, "ann0": ann, "phi0": p_hi, "plo0": p_lo,
                             "collected": 0.0, "t0": E.now_ts(), "last_ts": E.now_ts()}
        opened += 1
        E.log("xfund", f"OPEN  {x} {ann*100:.0f}%/yr short {hi} / long {lo} (held {cand[x]} scans)")
    for x in list(cand):                          # drop candidates that stopped qualifying
        if x not in qualifying:
            del cand[x]
    s["candidates"] = cand

    E.save_state(STATE, s)
    E.log("xfund", f"scan #{s['scans']} done — open={len(s['positions'])} new={opened} "
                   f"closed={closed} eq=${s['equity']:.2f} (diff collected ${s['diff_collected']:.2f})")


def report():
    s = E.load_state(STATE, DEFAULT)
    c = [t for t in s["closed"] if isinstance(t.get("pnl"), (int, float))]
    print(f"XFUND-ARB  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  closed {len(c)}  "
          f"open {len(s['positions'])}  scans {s.get('scans',0)}")
    if c:
        wins = sum(1 for t in c if t["pnl"] > 0)
        print(f"  win-rate {100*wins/len(c):.0f}%  differential collected ${s['diff_collected']:.2f}")


if __name__ == "__main__":
    import sys
    report() if "--report" in sys.argv else scan()
