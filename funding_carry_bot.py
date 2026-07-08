#!/usr/bin/env python3
"""Funding-carry harvest — paper, keyless, $0.  NON-PREDICTIVE.

Mechanism: when a perp's annualized funding is stretched, enter the DELTA-NEUTRAL
carry — short the perp + long spot when funding is positive (longs pay shorts → we
collect), or the reverse when negative. The hedge cancels price direction, so realized
P&L ≈ funding accrued − fees − residual basis drift.

HONEST TRAP: carry is thin and capacity-bounded. Two legs × round-trip = 4 taker fees
(~0.20% of notional), so funding must clear that plus basis slippage to be real. Extreme
funding lives on thin/new alts where real capacity is tiny and spot borrow is the binding
constraint — paper funding-collected ≠ real money. The graduation gate decides.

Universe is DYNAMIC (top liquidity, spot-hedgeable) and pulled via BULK fetches (one call
each for all funding rates / perp tickers / spot tickers) so it scales to any size cheaply.
"""
import edgelib as E

STATE      = E.BASE / "funding_state.json"
ENTER_ANN  = 0.10     # enter when |annualized funding| > 10%
EXIT_ANN   = 0.03     # exit when it decays back below 3%
MIN_HOLD_H = 144      # 6 days: a "decay" exit before this just pays the round-trip fee for
                       # nothing (2026-07-04 finding: median 166 decay-closes held 9.2h vs a
                       # ~5.8-day fee-breakeven at the median 10.1% entry rate -- net -$17.55).
                       # Does NOT apply to a genuine "flip" (funding reversed against the
                       # position) -- that's a real bleed, exit immediately regardless of hold.
MIN_ENTRY_DEPTH = 25000  # only enter carries with ≥$25k top-of-book — thin-alt funding is
                         # NOT capturable (the capacity-auditor finding, as an entry filter)
NOTIONAL   = 100.0    # per-leg paper notional
MAX_OPEN   = 45       # concurrency cap
FEE        = E.FEES["binance"]   # set 0.0 for a gross sim
UNIVERSE_N = 60       # how many top-liquidity spot-hedgeable perps to consider
FALLBACK   = ["BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT",
              "DOGE/USDT:USDT", "BNB/USDT:USDT", "ADA/USDT:USDT", "AVAX/USDT:USDT",
              "LINK/USDT:USDT", "SUI/USDT:USDT", "TON/USDT:USDT", "TRX/USDT:USDT"]

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "funding_collected": 0.0,
           "scans": 0}


def spot_sym(perp):           # "BTC/USDT:USDT" -> "BTC/USDT"
    return perp.split(":")[0]


def build_universe(pts, spot_markets, n=UNIVERSE_N):
    """Top-n perps by 24h quote volume that ALSO have a binance SPOT market (need the
    spot leg to hedge; filtering to spot-available keeps it crypto, skipping tokenized-
    equity perps like MSTR/QQQ/XAU). Reads the already-fetched bulk ticker dict."""
    cands = [(sym, (t or {}).get("quoteVolume") or 0) for sym, t in pts.items()
             if sym.endswith("/USDT:USDT") and spot_sym(sym) in spot_markets]
    cands.sort(key=lambda x: -x[1])
    return [sym for sym, _ in cands[:n]] or FALLBACK


def scan():
    s  = E.load_state(STATE, DEFAULT)
    bp = E.binance_perp()
    bs = E.binance_spot()
    s["scans"] = s.get("scans", 0) + 1
    opened = closed = 0

    # one bulk pull each — three calls total regardless of universe size
    try:
        frs = bp.fetch_funding_rates()
        pts = bp.fetch_tickers()
        sts = bs.fetch_tickers()
    except Exception as e:
        E.log("funding", f"bulk data fetch failed: {type(e).__name__} — skipping scan")
        E.save_state(STATE, s)
        return
    spot_markets = set(sts.keys())

    def quote(sym):
        fr = (frs.get(sym) or {}).get("fundingRate")
        pp = (pts.get(sym) or {}).get("last")
        sp = (sts.get(spot_sym(sym)) or {}).get("last")
        return (fr, pp, sp) if (fr is not None and pp and sp) else None

    # ── manage / exit open carries ──────────────────────────────────────────
    for sym in list(s["positions"]):
        q = quote(sym)
        if q is None:
            continue
        fr, pp, sp = q
        pos = s["positions"][sym]
        ann = E.annualized_funding(fr)
        elapsed_h = max(0.0, (E.now_ts() - pos["last_ts"]) / 3600.0)
        pos["funding"] += pos["sign"] * fr * NOTIONAL * (elapsed_h / 8.0)
        pos["last_ts"]  = E.now_ts()

        flipped = pos["sign"] * fr < 0          # funding reversed against the carry → bleeding
        held_h = (E.now_ts() - pos["t0"]) / 3600.0
        decayed = abs(ann) <= EXIT_ANN
        # a mere decay is only worth closing once held long enough to have plausibly earned
        # back the round-trip fee; a flip (actively bleeding) still exits immediately
        if flipped or (decayed and held_h >= MIN_HOLD_H):
            basis = NOTIONAL * ((sp / pos["sp0"] - 1) - (pp / pos["pp0"] - 1))
            fees  = 4 * FEE * NOTIONAL
            pnl   = pos["funding"] + basis - fees
            s["equity"] += pnl
            s["funding_collected"] += pos["funding"]
            s["closed"].append({"sym": sym, "ann_entry": pos["ann0"], "ann_exit": ann,
                                 "reason": "flip" if flipped else "decay",
                                 "funding": round(pos["funding"], 4), "basis": round(basis, 4),
                                 "fees": round(fees, 4), "pnl": round(pnl, 4),
                                 "held_h": round((E.now_ts() - pos["t0"]) / 3600, 1),
                                 "ts": E.now_iso()})
            del s["positions"][sym]
            closed += 1
            E.log("funding", f"CLOSE {sym} [{'flip' if flipped else 'decay'}] ann {ann:+.1%} "
                             f"funding={pos['funding']:+.3f} pnl={pnl:+.3f} eq={s['equity']:.2f}")

    # ── scan for new carries ────────────────────────────────────────────────
    for sym in build_universe(pts, spot_markets):
        if sym in s["positions"] or len(s["positions"]) >= MAX_OPEN:
            continue
        q = quote(sym)
        if q is None:
            continue
        fr, pp, sp = q
        ann = E.annualized_funding(fr)
        if abs(ann) > ENTER_ANN:
            try:                                  # capacity gate — skip uncapturable thin alts
                ob = bp.fetch_order_book(sym, limit=5)
                dep = min(sum(b[0] * b[1] for b in ob["bids"][:5]) if ob.get("bids") else 0,
                          sum(a[0] * a[1] for a in ob["asks"][:5]) if ob.get("asks") else 0)
            except Exception:
                dep = 0
            if dep < MIN_ENTRY_DEPTH:
                continue
            sign = 1 if fr > 0 else -1   # +funding: short perp (collect); −: long perp
            s["positions"][sym] = {"sign": sign, "ann0": ann, "pp0": pp, "sp0": sp, "depth": round(dep),
                                   "funding": 0.0, "t0": E.now_ts(), "last_ts": E.now_ts()}
            opened += 1
            E.log("funding", f"OPEN  {sym} ann {ann:+.1%} depth ${dep/1e3:.0f}k "
                             f"side={'short-perp' if sign>0 else 'long-perp'}")

    E.save_state(STATE, s)
    E.log("funding", f"scan #{s['scans']} done — open={len(s['positions'])} "
                     f"new={opened} closed={closed} eq=${s['equity']:.2f} "
                     f"(funding collected ${s['funding_collected']:.2f})")


def report():
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    tot = s["equity"] - 1000.0
    print(f"FUNDING-CARRY  eq ${s['equity']:.2f}  pnl {tot:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}")
    if c:
        wins = sum(1 for t in c if t["pnl"] > 0)
        print(f"  win-rate {100*wins/len(c):.0f}%  funding collected ${s['funding_collected']:.2f}")


if __name__ == "__main__":
    import sys
    report() if "--report" in sys.argv else scan()
