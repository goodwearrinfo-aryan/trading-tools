#!/usr/bin/env python3
"""
funding_carry_tracker.py — FORWARD-ONLY paper tracker for the delta-neutral
BTC funding-carry premium (the workhorse row in HARVEST.md).

This is the honest sibling of funding_lab.py: that file BACKTESTS the premium;
this one ACCRUES it forward from real, keyless funding prints so the edge earns
REAL exits over time instead of a backtest curve. It is paper-only and unlevered.

Position model (matches HARVEST.md):
  - Δ-neutral: short-perp + long-spot, $NOTIONAL, full collateral, 1x (no liq tail).
  - Each 8h period collects the funding rate on the short-perp leg.
  - Open cost charged ONCE at open (2 legs taker ~0.08%); close cost reserved.
  - Stand-down rule: if trailing-9-period funding < 0, FLAG to stand down (close
    both legs, accept zero carry) rather than bleed — per the harvest design.

Forward-only: the FIRST run opens the position and collects NOTHING (no
backfill — backfilled funding would be fake "realized" history). Each later run
collects every NEW 8h print since the last run. State is atomic (tmp+replace),
keyless, fail-soft (a fetch outage logs an error record and exits 0).

Usage:  python3 funding_carry_tracker.py            # one accrual cycle + report
        python3 funding_carry_tracker.py --report   # report only, no fetch
        python3 funding_carry_tracker.py --reset     # wipe state (re-open fresh)
"""
import os, sys, json, time, urllib.request, statistics, datetime

HERE        = os.path.dirname(os.path.abspath(__file__))
STATE_PATH  = os.path.join(HERE, "funding_carry_state.json")
SYMBOL      = "BTCUSDT"
NOTIONAL    = 10_000.0          # $ paper notional (unlevered, full collateral)
PERIODS_YR  = 365 * 3          # 8h funding -> 1095 periods/yr
COST_LEG    = 0.0004           # one perp leg taker ~0.04%
COST_OPEN   = COST_LEG * 2     # open both legs ~0.08% (close reserved, charged on stand-down)
STANDDOWN_LOOKBACK = 9         # trailing periods for the negative-funding stand-down rule
FAPI        = "https://fapi.binance.com"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "funding-carry-tracker/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def fetch_recent_funding(symbol, limit=1000):
    """Most-recent funding prints (keyless). No startTime => latest `limit` rows."""
    url = f"{FAPI}/fapi/v1/fundingRate?symbol={symbol}&limit={limit}"
    batch = _get(url)
    rows = [{"t": int(x["fundingTime"]),
             "f": float(x["fundingRate"]),
             "p": float(x["markPrice"])} for x in batch]
    rows.sort(key=lambda r: r["t"])
    return rows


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


def _new_state(latest_t, spot):
    return {
        "opened_t": latest_t,
        "opened_spot": spot,
        "notional": NOTIONAL,
        "open_cost": NOTIONAL * COST_OPEN,
        "last_collected_t": latest_t,   # forward-only: nothing before now is "realized"
        "periods": [],                  # forward-only ledger: {t, f, carry_usd}
        "errors": [],
        "schema": 1,
    }


def accrue(state, rows):
    """Collect every NEW funding print since last_collected_t into the ledger."""
    new = [r for r in rows if r["t"] > state["last_collected_t"]]
    for r in new:
        state["periods"].append({
            "t": r["t"], "f": r["f"], "carry_usd": round(r["f"] * state["notional"], 4)})
        state["last_collected_t"] = r["t"]
    return len(new)


def report(state, latest_f=None):
    periods = state["periods"]
    n = len(periods)
    gross = sum(p["carry_usd"] for p in periods)
    net = gross - state["open_cost"]
    days_open = (state["last_collected_t"] - state["opened_t"]) / 1000 / 86400
    ann_pct = (net / state["notional"]) / (days_open / 365) * 100 if days_open > 0.04 else 0.0
    n_neg = sum(1 for p in periods if p["f"] < 0)

    # stand-down rule: trailing-N funding mean < 0 => flag
    trail = [p["f"] for p in periods[-STANDDOWN_LOOKBACK:]]
    trail_mean = statistics.mean(trail) if trail else 0.0
    standdown = len(trail) >= STANDDOWN_LOOKBACK and trail_mean < 0

    print("=" * 66)
    print("FUNDING-CARRY PAPER TRACKER (Δ-neutral, unlevered, forward-only)")
    print("=" * 66)
    print(f"opened        : {_iso(state['opened_t'])}  @ spot ${state['opened_spot']:,.0f}")
    print(f"notional      : ${state['notional']:,.0f}   open cost ${state['open_cost']:.2f} (close reserved)")
    print(f"periods held  : {n} x 8h (~{days_open:.1f} days)   funding negative {n_neg}/{n}")
    print(f"gross carry   : ${gross:+.2f}")
    print(f"NET carry     : ${net:+.2f}   realized annualized {ann_pct:+.2f}%")
    if latest_f is not None:
        print(f"latest funding: {latest_f*100:+.5f}%/8h  (annualized {latest_f*PERIODS_YR*100:+.2f}%)")
    if n >= STANDDOWN_LOOKBACK:
        flag = "⚠️  STAND DOWN" if standdown else "ok (carry positive)"
        print(f"stand-down    : trailing-{STANDDOWN_LOOKBACK} funding {trail_mean*100:+.5f}%/8h  -> {flag}")
    else:
        print(f"stand-down    : need {STANDDOWN_LOOKBACK} periods to evaluate (have {n})")
    if state.get("errors"):
        print(f"recent errors : {len(state['errors'])} (last: {state['errors'][-1]['msg'][:60]})")
    print("=" * 66)
    print("paper-only · unlevered · forward-accrued real funding, not a backtest")


def main():
    args = set(sys.argv[1:])

    if "--reset" in args:
        if os.path.exists(STATE_PATH):
            os.remove(STATE_PATH)
        print("state reset — next run opens a fresh paper position.")
        return

    state = _load_state()

    if "--report" in args:
        if not state:
            print("no state yet — run without --report to open the position.")
            return
        report(state)
        return

    # accrual cycle — fail-soft on any fetch error
    try:
        rows = fetch_recent_funding(SYMBOL)
        if not rows:
            raise ValueError("empty funding batch")
    except Exception as e:  # noqa: BLE001 — fail-soft by design
        if state:
            state.setdefault("errors", []).append(
                {"t": int(time.time() * 1000), "msg": f"{type(e).__name__}: {e}"})
            state["errors"] = state["errors"][-20:]
            _atomic_write(STATE_PATH, state)
            print(f"fetch failed ({type(e).__name__}: {e}) — logged, position untouched.")
            report(state)
        else:
            print(f"fetch failed ({type(e).__name__}: {e}) — no position to open yet.")
        return  # exit 0 — silence != success, but an outage must not crash the job

    latest = rows[-1]
    if state is None:
        state = _new_state(latest["t"], latest["p"])
        _atomic_write(STATE_PATH, state)
        print(f"opened paper position @ {_iso(latest['t'])} spot ${latest['p']:,.0f} "
              f"(forward-only; collecting from next 8h print).\n")
        report(state, latest_f=latest["f"])
        return

    n_new = accrue(state, rows)
    _atomic_write(STATE_PATH, state)
    print(f"collected {n_new} new 8h funding print(s).\n")
    report(state, latest_f=latest["f"])


if __name__ == "__main__":
    main()
