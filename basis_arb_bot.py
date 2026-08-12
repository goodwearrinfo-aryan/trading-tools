#!/usr/bin/env python3
"""Cross-venue basis arb — paper, keyless, $0.  NON-PREDICTIVE.

Mechanism: the SAME perp on Binance / Bybit / OKX should price identically. When one
venue's ASK is below another venue's BID by more than the round-trip taker fee, you can
buy cheap / sell dear and capture the convergence. Market-neutral.

HONEST TRAP (Lesson 23 — "most cross-venue gaps are dead"): the edge lives on the
EXECUTABLE book, not last-trade/mid. This bot compares best-ASK vs best-BID across
venues and nets BOTH venues' taker fees (~0.11%). Real gaps are ~0.01% (far under fees),
so it will almost always find NOTHING. Printing "no edge" is the correct, honest output
— a cross-venue bot that constantly fires is marking to mid and lying.
"""
import edgelib as E
from itertools import permutations

STATE    = E.BASE / "basis_state.json"
VENUES   = ["binance", "bybit", "okx"]
UNIVERSE = [f"{c}/USDT:USDT" for c in (
    "BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "LINK", "AVAX", "ADA", "SUI",
    "NEAR", "TON", "LTC", "DOT", "TRX", "APT", "ARB", "OP", "FIL", "UNI",
    "ATOM", "INJ", "AAVE", "ENA", "TIA", "SEI", "WLD", "ETC", "XLM", "PEPE")]
# mid-liquidity alts more likely to show a transient cross-venue gap than majors
NOTIONAL = 100.0
EXIT_BPS = 1.0     # close when the gap converges to < 1 bp of mid

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0,
           "best_gap_bps_seen": 0.0}


def book(ex, sym):
    """best (bid, ask) via top-of-book; falls back to ticker bid/ask."""
    try:
        ob = ex.fetch_order_book(sym, limit=5)
        return ob["bids"][0][0], ob["asks"][0][0]
    except Exception:
        t = ex.fetch_ticker(sym)
        return t.get("bid"), t.get("ask")


def scan():
    s = E.load_state(STATE, DEFAULT)
    s["scans"] = s.get("scans", 0) + 1
    venues = E.live_venues(need=("fetchTickers",), minimum=2) or []
    if not venues:                      # cross-venue needs >=2 reachable venues; say so LOUDLY
        s["last_error"] = f"{E.now_iso()} only <2 live venues — cross-venue basis cannot run here"
        s["feed_fail_scans"] = s.get("feed_fail_scans", 0) + 1
        E.save_state(STATE, s); return s
    s.pop("last_error", None); s["venues"] = venues
    ex = {v: E.exch(v) for v in venues}
    opened = closed = rejected = 0
    best_seen = 0.0

    # ── manage open arbs: close on convergence ──────────────────────────────
    for key in list(s["positions"]):
        pos = s["positions"][key]
        sym = pos["sym"]
        try:
            _, a_ask = book(ex[pos["buy_at"]], sym)
            b_bid, _ = book(ex[pos["sell_at"]], sym)
        except Exception:
            continue
        if a_ask is None or b_bid is None:     # a venue book momentarily unavailable → skip, don't crash
            continue
        mid = (a_ask + b_bid) / 2
        gap_bps = (b_bid - a_ask) / mid * 1e4
        if gap_bps < EXIT_BPS:                 # converged → realize the captured spread
            fee = (E.FEES[pos["buy_at"]] + E.FEES[pos["sell_at"]]) * NOTIONAL
            captured = pos["entry_gap_bps"] / 1e4 * NOTIONAL
            pnl = captured - fee
            s["equity"] += pnl
            s["closed"].append({**pos, "exit_gap_bps": round(gap_bps, 3),
                                 "pnl": round(pnl, 4), "ts": E.now_iso()})
            del s["positions"][key]
            closed += 1
            E.log("basis", f"CLOSE {key} captured {pos['entry_gap_bps']:.2f}bp pnl={pnl:+.3f}")

    # ── scan every venue pair for a fee-clearing gap ────────────────────────
    for sym in UNIVERSE:
        quotes = {}
        for v in venues:
            try:
                bid, ask = book(ex[v], sym)
                if bid and ask:
                    quotes[v] = (bid, ask)
            except Exception:
                continue
        for buy_at, sell_at in permutations(quotes, 2):
            ask = quotes[buy_at][1]            # we pay the ask at buy venue
            bid = quotes[sell_at][0]           # we hit the bid at sell venue
            mid = (ask + bid) / 2
            gap_bps = (bid - ask) / mid * 1e4
            best_seen = max(best_seen, gap_bps)
            fee_bps = (E.FEES[buy_at] + E.FEES[sell_at]) * 1e4
            key = f"{sym}|{buy_at}->{sell_at}"
            if gap_bps > fee_bps and key not in s["positions"]:
                # RE-CONFIRM before booking. The `quotes` above came from a
                # SEQUENTIAL per-venue sweep, so a fast-moving book yields a
                # PHANTOM cross (venue A's already-stale bid > venue B's ask)
                # that was never simultaneously executable — Lesson 23, the exact
                # trap this bot's docstring warns about. Re-fetch BOTH legs
                # back-to-back and require the fee-clearing gap to SURVIVE; if it
                # evaporates it was a snapshot artifact, not an arb. Book the
                # RE-CONFIRMED gap (the executable one), never the first quote.
                try:
                    _, ask2 = book(ex[buy_at], sym)
                    bid2, _ = book(ex[sell_at], sym)
                except Exception:
                    ask2 = bid2 = None
                if not ask2 or not bid2:
                    continue
                gap2 = (bid2 - ask2) / ((ask2 + bid2) / 2) * 1e4
                if gap2 <= fee_bps:
                    rejected += 1
                    E.log("basis", f"REJECT {key} phantom cross {gap_bps:.2f}bp→"
                                   f"{gap2:.2f}bp on re-fetch (<fee {fee_bps:.2f}bp)")
                    continue
                s["positions"][key] = {"sym": sym, "buy_at": buy_at, "sell_at": sell_at,
                                       "entry_gap_bps": round(gap2, 3),
                                       "fee_bps": round(fee_bps, 3), "t0": E.now_iso()}
                opened += 1
                E.log("basis", f"OPEN  {key} gap {gap_bps:.2f}→{gap2:.2f}bp (re-confirmed) "
                               f"> fee {fee_bps:.2f}bp")

    s["best_gap_bps_seen"] = round(max(s.get("best_gap_bps_seen", 0.0), best_seen), 3)
    E.save_state(STATE, s)
    E.log("basis", f"scan #{s['scans']} done — open={len(s['positions'])} new={opened} "
                   f"rejected={rejected} (phantom) closed={closed} eq=${s['equity']:.2f} | "
                   f"best gap this scan {best_seen:.2f}bp "
                   f"(fee wall ~{(2*E.FEES['binance'])*1e4:.1f}bp)")


def report():
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"BASIS-ARB  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}")
    print(f"  best cross-venue gap ever seen: {s.get('best_gap_bps_seen',0):.2f}bp "
          f"(needs > ~11bp to clear fees)")


if __name__ == "__main__":
    import sys
    report() if "--report" in sys.argv else scan()
