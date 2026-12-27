#!/usr/bin/env python3
"""
funding_carry_v2.py — the SMARTER sibling of funding_carry_tracker.py.
Same premium (delta-neutral funding carry, paper, unlevered, forward-only),
four upgrades — selection, not prediction:

  1. STAND-DOWN ACTS: trailing-9 funding mean < 0 -> CLOSE (paper) and go flat,
     instead of just printing a warning. Re-enters when trailing-3 annualized
     funding recovers above +3%/yr (hysteresis so it doesn't churn).
  2. VENUE SELECTION: accrues on whichever of binance/bybit/okx currently pays
     the best trailing funding; switches only when the gap > 3%/yr (switch cost
     = 2 perp-leg fees, charged honestly to the ledger).
  3. BASIS SIGNAL: each run compares live funding vs the best Deribit dated-
     futures annualized basis and LOGS which is richer (signal only — no
     instrument switch, accounting stays pure funding).
  4. ETH SECOND LEG: BTC + ETH, both deep persistent-payer funding markets.
     Deliberately NOTHING beyond those two (the 2026-07-14 backtest killed
     alt-spike chasing: n=1112, win 5%, CI [-0.159,-0.131], all fee-bleed).

Forward-only like v1: first run opens and collects NOTHING (no backfilled
"realized" history). Each later run collects every NEW print since last run
from the HELD venue's own history endpoint. Atomic state, keyless, fail-soft.
v1 keeps running untouched — its 47-period track record is not inherited.

Usage:  python3 funding_carry_v2.py            # one accrual cycle + report
        python3 funding_carry_v2.py --report   # report only, no fetch
        python3 funding_carry_v2.py --reset    # wipe state (re-open fresh)
"""
import os, sys, json, time, urllib.request, statistics, datetime

HERE        = os.path.dirname(os.path.abspath(__file__))
STATE_PATH  = os.path.join(HERE, "funding_carry_v2_state.json")
ASSETS      = ["BTC", "ETH"]
NOTIONAL    = 10_000.0          # $ paper notional PER ASSET (unlevered)
PERIODS_YR  = 365 * 3           # 8h funding -> 1095 periods/yr
COST_LEG    = 0.0004            # one leg taker ~0.04%
COST_OPEN   = COST_LEG * 2      # open both legs ~0.08% (same on close)
COST_SWITCH = COST_LEG * 2      # venue switch moves only the perp leg: close+open
STANDDOWN_LOOKBACK = 9          # trailing prints for the stand-down rule
REENTER_ANN = 0.03              # re-enter when trailing-3 annualized > +3%/yr
SWITCH_ANN  = 0.03              # switch venue only when gap > 3%/yr (trailing-3)
VENUES      = ["binance", "bybit", "okx"]


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "funding-carry-v2/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


# ── per-venue funding HISTORY (keyless; newest-normalized to [{t, f}] ascending) ──
def hist_binance(asset, limit=100):
    d = _get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={asset}USDT&limit={limit}")
    return sorted([{"t": int(x["fundingTime"]), "f": float(x["fundingRate"])} for x in d],
                  key=lambda r: r["t"])

def hist_bybit(asset, limit=100):
    d = _get(f"https://api.bybit.com/v5/market/funding/history?category=linear"
             f"&symbol={asset}USDT&limit={limit}")
    return sorted([{"t": int(x["fundingRateTimestamp"]), "f": float(x["fundingRate"])}
                   for x in d["result"]["list"]], key=lambda r: r["t"])

def hist_okx(asset, limit=100):
    d = _get(f"https://www.okx.com/api/v5/public/funding-rate-history"
             f"?instId={asset}-USDT-SWAP&limit={limit}")
    return sorted([{"t": int(x["fundingTime"]), "f": float(x["realizedRate"] if "realizedRate" in x
                    and x["realizedRate"] else x["fundingRate"])}
                   for x in d["data"]], key=lambda r: r["t"])

HIST = {"binance": hist_binance, "bybit": hist_bybit, "okx": hist_okx}


def spot_price(asset):
    d = _get(f"https://api.binance.com/api/v3/ticker/price?symbol={asset}USDT")
    return float(d["price"])


def trailing_ann(rows, n=3):
    """Annualized mean of the last n funding prints (assumes 8h cadence)."""
    tail = [r["f"] for r in rows[-n:]]
    return statistics.mean(tail) * PERIODS_YR if tail else 0.0


def venue_scan(asset):
    """Trailing-3 annualized funding per venue. Fail-soft per venue."""
    out = {}
    for v in VENUES:
        try:
            out[v] = {"rows": HIST[v](asset), "ann3": None}
            out[v]["ann3"] = trailing_ann(out[v]["rows"], 3)
        except Exception as e:  # noqa: BLE001 — one venue down must not kill the scan
            out[v] = {"rows": [], "ann3": None, "err": f"{type(e).__name__}"}
    return out


def basis_signal():
    """Best Deribit BTC dated-future annualized basis vs index (signal only)."""
    try:
        ins = _get("https://www.deribit.com/api/v2/public/get_instruments"
                   "?currency=BTC&kind=future")["result"]
        best = None
        for i in ins:
            if i["instrument_name"].endswith("PERPETUAL"):
                continue
            tk = _get(f"https://www.deribit.com/api/v2/public/ticker"
                      f"?instrument_name={i['instrument_name']}")["result"]
            days = (i["expiration_timestamp"] / 1000 - time.time()) / 86400
            if days < 7 or not tk.get("index_price"):
                continue
            ann = (tk["mark_price"] / tk["index_price"] - 1) * (365 / days)
            if best is None or ann > best[1]:
                best = (i["instrument_name"], ann)
        return best
    except Exception:  # noqa: BLE001
        return None


# ── state ─────────────────────────────────────────────────────────────────────
def _atomic_write(path, obj):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, path)


def _load_state():
    if not os.path.exists(STATE_PATH):
        return None
    try:
        with open(STATE_PATH) as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError):
        return None


def _iso(ms):
    return datetime.datetime.fromtimestamp(
        ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%MZ")


def _new_leg(venue, latest_t, spot):
    return {"status": "active", "venue": venue, "opened_t": latest_t,
            "opened_spot": spot, "last_collected_t": latest_t,
            "periods": [], "costs_usd": round(NOTIONAL * COST_OPEN, 2),
            "events": [{"t": latest_t, "ev": f"open@{venue}"}]}


# ── per-leg cycle logic ───────────────────────────────────────────────────────
def leg_cycle(asset, leg, scan):
    """One accrual+decision cycle for one asset leg. Mutates leg in place."""
    held = leg.get("venue")
    live = {v: s for v, s in scan.items() if s["ann3"] is not None}
    if not live:
        leg.setdefault("errors", []).append(
            {"t": int(time.time() * 1000), "msg": "all venues unreachable"})
        leg["errors"] = leg["errors"][-20:]
        return

    if leg["status"] == "active":
        # 1) accrue new prints from the HELD venue (forward-only)
        rows = scan.get(held, {}).get("rows") or []
        new = [r for r in rows if r["t"] > leg["last_collected_t"]]
        for r in new:
            leg["periods"].append({"t": r["t"], "f": r["f"], "venue": held,
                                   "carry_usd": round(r["f"] * NOTIONAL, 4)})
            leg["last_collected_t"] = r["t"]

        # 2) stand-down ACTS: trailing-9 of what we actually collected < 0 -> close.
        #    Only prints collected since the current entry count, so the prints that
        #    caused a stand-down can't close the leg again right after it re-enters
        #    (that was a round trip of open+close fees per cycle).
        entered = leg.get("entered_t", leg["opened_t"])
        since_entry = [p["f"] for p in leg["periods"] if p["t"] > entered]
        trail = since_entry[-STANDDOWN_LOOKBACK:]
        if len(trail) >= STANDDOWN_LOOKBACK and statistics.mean(trail) < 0:
            leg["status"] = "standdown"
            leg["costs_usd"] = round(leg["costs_usd"] + NOTIONAL * COST_OPEN, 2)  # close both legs
            leg["events"].append({"t": int(time.time() * 1000), "ev": "standdown-close"})
            return

        # 3) venue selection: switch the perp leg if another venue pays >3%/yr more
        best_v = max(live, key=lambda v: live[v]["ann3"])
        if held in live and best_v != held and \
           live[best_v]["ann3"] - live[held]["ann3"] > SWITCH_ANN:
            leg["costs_usd"] = round(leg["costs_usd"] + NOTIONAL * COST_SWITCH, 2)
            leg["events"].append({"t": int(time.time() * 1000),
                                  "ev": f"switch {held}->{best_v} "
                                        f"({live[held]['ann3']:+.1%} -> {live[best_v]['ann3']:+.1%})"})
            leg["venue"] = best_v
            # forward-only on the new venue too: collect only prints after NOW
            leg["last_collected_t"] = max(leg["last_collected_t"],
                                          max((r["t"] for r in live[best_v]["rows"]), default=0))

    elif leg["status"] == "standdown":
        # re-entry: best venue's trailing-3 annualized back above threshold
        best_v = max(live, key=lambda v: live[v]["ann3"])
        if live[best_v]["ann3"] > REENTER_ANN:
            leg["status"] = "active"
            leg["venue"] = best_v
            leg["costs_usd"] = round(leg["costs_usd"] + NOTIONAL * COST_OPEN, 2)
            leg["last_collected_t"] = max((r["t"] for r in live[best_v]["rows"]), default=int(time.time() * 1000))
            leg["entered_t"] = leg["last_collected_t"]
            leg["events"].append({"t": int(time.time() * 1000), "ev": f"re-enter@{best_v} "
                                  f"({live[best_v]['ann3']:+.1%})"})


# ── report ────────────────────────────────────────────────────────────────────
def leg_summary(leg, now_ms=None):
    """Net dollars and %/yr for one leg, annualised over calendar time.

    The clock runs from opening to the last collected print while the leg is
    active, and to now while it stands down: the notional is still committed
    to the trade, so idle days count. Ending at the last print during a stand
    down used to leave those days out and overstate %/yr the longer the leg
    sat idle.
    """
    gross = sum(p["carry_usd"] for p in leg["periods"])
    net = gross - leg["costs_usd"]
    end_t = leg["last_collected_t"]
    if leg.get("status") == "standdown":
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        end_t = max(end_t, now_ms)
    days = max((end_t - leg["opened_t"]) / 1000 / 86400, 0)
    ann = (net / NOTIONAL) / (days / 365) * 100 if days > 0.04 else 0.0
    return {"gross": gross, "net": net, "days": days, "ann_pct": ann}


def report(state, scans=None, basis=None):
    print("=" * 70)
    print("FUNDING-CARRY v2 (Δ-neutral, unlevered, venue-select, acting stand-down)")
    print("=" * 70)
    tot_net = 0.0
    for asset in ASSETS:
        leg = state["legs"].get(asset)
        if not leg:
            continue
        summ = leg_summary(leg)
        gross, net, ann = summ["gross"], summ["net"], summ["ann_pct"]
        tot_net += net
        n_neg = sum(1 for p in leg["periods"] if p["f"] < 0)
        switches = sum(1 for e in leg["events"] if e["ev"].startswith("switch"))
        print(f"[{asset}] {leg['status'].upper():9s} venue={leg['venue']:8s} "
              f"periods={len(leg['periods'])} (neg {n_neg})  "
              f"gross ${gross:+.2f}  costs ${leg['costs_usd']:.2f}  "
              f"NET ${net:+.2f} ({ann:+.2f}%/yr)  switches={switches}")
        if scans and asset in scans:
            live = {v: s["ann3"] for v, s in scans[asset].items() if s["ann3"] is not None}
            row = "  ".join(f"{v}:{a:+.1%}" for v, a in sorted(live.items(), key=lambda x: -x[1]))
            print(f"      venue funding (trailing-3, ann): {row}")
    print(f"TOTAL NET: ${tot_net:+.2f}  (2 legs x ${NOTIONAL:,.0f})")
    if basis:
        print(f"basis signal : best dated future {basis[0]} at {basis[1]:+.2%}/yr "
              f"(vs funding above — signal only, no switch)")
    print("=" * 70)
    print("paper-only · unlevered · forward-accrued real funding · v1 untouched")


def main():
    args = set(sys.argv[1:])
    if "--reset" in args:
        if os.path.exists(STATE_PATH):
            os.remove(STATE_PATH)
        print("v2 state reset — next run opens fresh paper positions.")
        return

    state = _load_state()
    if "--report" in args:
        if not state:
            print("no v2 state yet — run without --report to open positions.")
            return
        report(state)
        return

    scans = {a: venue_scan(a) for a in ASSETS}

    if state is None:
        state = {"schema": 2, "legs": {}}
        for asset in ASSETS:
            live = {v: s for v, s in scans[asset].items() if s["ann3"] is not None}
            if not live:
                print(f"[{asset}] all venues unreachable — will try next run.")
                continue
            best_v = max(live, key=lambda v: live[v]["ann3"])
            latest_t = max((r["t"] for r in live[best_v]["rows"]),
                           default=int(time.time() * 1000))
            try:
                spot = spot_price(asset)
            except Exception:  # noqa: BLE001
                spot = 0.0
            state["legs"][asset] = _new_leg(best_v, latest_t, spot)
            print(f"[{asset}] opened paper leg @ {best_v} "
                  f"(trailing-3 funding {live[best_v]['ann3']:+.1%}/yr), spot ${spot:,.0f} "
                  f"— forward-only, collecting from next print.")
        _atomic_write(STATE_PATH, state)
        print()
        report(state, scans, basis_signal())
        return

    for asset in ASSETS:
        leg = state["legs"].get(asset)
        if leg is None:          # a leg that failed to open on a previous run
            live = {v: s for v, s in scans[asset].items() if s["ann3"] is not None}
            if live:
                best_v = max(live, key=lambda v: live[v]["ann3"])
                latest_t = max((r["t"] for r in live[best_v]["rows"]),
                               default=int(time.time() * 1000))
                try:
                    spot = spot_price(asset)
                except Exception:  # noqa: BLE001
                    spot = 0.0
                state["legs"][asset] = _new_leg(best_v, latest_t, spot)
            continue
        leg_cycle(asset, leg, scans[asset])

    _atomic_write(STATE_PATH, state)
    report(state, scans, basis_signal())


if __name__ == "__main__":
    main()
