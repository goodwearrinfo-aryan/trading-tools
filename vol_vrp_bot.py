#!/usr/bin/env python3
"""Vol / VRP harvest — paper, keyless, $0.  NON-PREDICTIVE.

Mechanism: Deribit's implied vol (DVOL index) usually sits above subsequently-realized
vol — the variance-risk premium. When implied − realized is rich, short vol and earn the
gap. Modeled as a vega-notional short: mark = VEGA × (IV_entry − RV_since_entry).

HONEST TRAP (memory: "only SKEW-RV is durable; naked short-vol is a crash trap"). This is
the NAKED VRP short — it bleeds the tail when realized vol spikes (convex against you).

⚠️  KNOWN LIMITATION (2026-07-08): The RV stop (CRASH_MULT = 1.5) does NOT reliably
protect against tail risk on a multi-day window. Realized vol is inherently a window
statistic and can spike unexpectedly mid-window. Proof: a 7-day ETH position lost −$586.17
when the RV stop fired at 2.1× its nominal cap. DO NOT rely on this stop for real money.

The durable version harvests SKEW vs RV from the options chain (delta-hedged, tail-aware)
— flagged as the real next step, not faked here. This runs SIGNAL-ONLY until that rebuild.
Treat a positive paper P&L as "the premium showed up THIS sample", never as proof.
"""
import edgelib as E

STATE       = E.BASE / "vol_state.json"
CCYS        = ["BTC", "ETH"]   # ONLY currencies with a live Deribit DVOL index (SOL/XRP
                               # return empty — do NOT add them, there's no implied-vol feed)
ENTER_VRP   = 5.0     # enter short-vol when (DVOL − RV) > 5 vol points
EXIT_VRP    = 1.0     # close when the premium decays below 1 point
VEGA        = 10.0    # paper $ P&L per vol point
HORIZON_H   = 168     # 7-day max hold
CRASH_MULT  = 1.5     # stop: if RV_since_entry > IV_entry × 1.5 → tail, force close
ENTRIES_ENABLED = False  # SIGNAL-ONLY (2026-07-08): RV stop doesn't reliably cap tail risk.
                         # Window statistics spike unpredictably. Kept for logging/monitoring only.
                         # Trade-only on delta-hedged SKEW-RV rebuild, never on naked short.

DEFAULT = {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0}


def dvol(ccy):
    d = E.exch("deribit")
    end = int(E.now_ts() * 1000)
    res = d.public_get_get_volatility_index_data(
        {"currency": ccy, "start_timestamp": end - 3 * 3600 * 1000,
         "end_timestamp": end, "resolution": "3600"})
    data = res["result"]["data"]
    return float(data[-1][4]) if data else None     # latest close of the index


def realized(ccy, hours):
    """annualized realized vol over the last `hours` hourly bars (perp klines)."""
    bp = E.binance_perp()
    n = max(3, min(hours, 720))
    ohlcv = bp.fetch_ohlcv(f"{ccy}/USDT:USDT", "1h", limit=n + 1)
    closes = [c[4] for c in ohlcv]
    return E.realized_vol(closes, periods_per_year=24 * 365) * 100.0   # in vol points


def scan():
    s = E.load_state(STATE, DEFAULT)
    s["scans"] = s.get("scans", 0) + 1
    opened = closed = 0

    for ccy in CCYS:
        try:
            iv = dvol(ccy)
            rv = realized(ccy, 168)         # trailing 7-day realized
        except Exception as e:
            E.log("vol", f"skip {ccy}: {type(e).__name__} {str(e)[:50]}")
            continue
        if iv is None:
            continue
        vrp = iv - rv

        # ── manage open short-vol ───────────────────────────────────────────
        if ccy in s["positions"]:
            pos = s["positions"][ccy]
            held_h = (E.now_ts() - pos["t0"]) / 3600.0
            rv_since = realized(ccy, max(1, int(held_h)))   # realized since entry (actual hold time)
            mark = VEGA * (pos["iv0"] - rv_since)           # short vol: profit if iv0 > realized
            # NOTE: RV stop is unreliable for 7-day windows; window statistics spike unpredictably
            crash = rv_since > pos["iv0"] * CRASH_MULT
            if vrp <= EXIT_VRP or held_h >= HORIZON_H or crash:
                reason = "crash" if crash else ("horizon" if held_h >= HORIZON_H else "decay")
                s["equity"] += mark
                s["closed"].append({"ccy": ccy, "iv0": round(pos["iv0"], 2),
                                    "rv_exit": round(rv_since, 2), "vrp0": round(pos["vrp0"], 2),
                                    "pnl": round(mark, 4), "reason": reason,
                                    "held_h": round(held_h, 1), "ts": E.now_iso()})
                del s["positions"][ccy]
                closed += 1
                E.log("vol", f"CLOSE {ccy} [{reason}] iv0={pos['iv0']:.1f} rv={rv_since:.1f} "
                             f"pnl={mark:+.2f} eq={s['equity']:.2f}")
            continue

        # ── enter when premium is rich ──────────────────────────────────────
        if vrp > ENTER_VRP:
            if not ENTRIES_ENABLED:
                E.log("vol", f"{ccy} VRP {vrp:+.1f}pts RICH (IV={iv:.1f} RV={rv:.1f}) — "
                             f"signal-only, entries retired; would-have-entered logged")
            else:
                s["positions"][ccy] = {"iv0": iv, "rv0": rv, "vrp0": vrp, "t0": E.now_ts()}
                opened += 1
                E.log("vol", f"OPEN  {ccy} short-vol  IV={iv:.1f} RV={rv:.1f} VRP={vrp:+.1f}pts")
        else:
            E.log("vol", f"{ccy} VRP {vrp:+.1f}pts (IV={iv:.1f} RV={rv:.1f}) — below enter thresh")

    E.save_state(STATE, s)
    E.log("vol", f"scan #{s['scans']} done — open={len(s['positions'])} new={opened} "
                 f"closed={closed} eq=${s['equity']:.2f}")


def report():
    s = E.load_state(STATE, DEFAULT)
    c = s["closed"]
    print(f"VOL-VRP  eq ${s['equity']:.2f}  pnl {s['equity']-1000:+.2f}  "
          f"closed {len(c)}  open {len(s['positions'])}  scans {s.get('scans',0)}")
    if c:
        crashes = sum(1 for t in c if t["reason"] == "crash")
        print(f"  closes: {len(c)}  crash-stops: {crashes}  "
              f"(crash-stops are the tail this trap is famous for)")


if __name__ == "__main__":
    import sys
    report() if "--report" in sys.argv else scan()
