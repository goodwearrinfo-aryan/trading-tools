"""Shared keyless primitives for the edge-bots suite — paper, $0, no API keys.

All four bots (funding-carry / cross-venue basis / vol-VRP / stat-arb pairs) target
NON-PREDICTIVE structural premia, the only edge family that has ever paid in this
project. None of them forecast direction. Each is honest about its own trap.
"""
import ccxt, json, os, time, math, urllib.request
import statistics as st
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).resolve().parent


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def now_ts() -> float:
    return time.time()


# ── atomic paper-state (crash/race-safe: tmp + replace) ─────────────────────────
def load_state(path, default: dict) -> dict:
    p = Path(path)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            p.rename(p.with_suffix(".json.corrupt"))
    return json.loads(json.dumps(default))   # deep copy of default


def save_state(path, state: dict):
    p = Path(path)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(p)


# ── keyless exchanges (public data only — NEVER pass keys here) ──────────────────
# Binance GEO-BLOCKS cloud IPs (451): every fetch works on a laptop and fails on a
# GitHub-hosted runner. Combined with the bots' `except Exception: return` that cost us
# 155 scans / 0 positions / equity untouched at 1000.0, while the workflows stayed GREEN
# (2026-08-12). So the feed is now a CHAIN, not one venue: first exchange that actually
# loads markets wins, and if the whole chain dies we record it LOUDLY in FEED_ERRORS
# instead of returning a silently-empty result. Order via FEED_CHAIN env.
# Perp and spot need DIFFERENT chains: kucoinfutures is a valid perp venue but has no spot
# market, and a shared chain silently handed the "spot" leg a futures exchange.
FEED_CHAIN = [x.strip() for x in os.environ.get("FEED_CHAIN", "binance,bybit,kucoinfutures,gate").split(",") if x.strip()]
SPOT_CHAIN = [x.strip() for x in os.environ.get("SPOT_CHAIN", "binance,bybit,kucoin,gate,mexc").split(",") if x.strip()]
FEED_ERRORS = []
_feed_cache = {}


def _mk_feed(name, perp):
    # defaultType must be set EXPLICITLY on both legs. Binance happens to default to spot,
    # but bybit defaults to SWAP — so an unset spot feed silently returned "BTC/USDT:USDT"
    # keys and every sts.get("BTC/USDT") came back None, i.e. zero entries with a healthy
    # feed. Never rely on a venue's default type.
    dt = ("future" if name == "binance" else "swap") if perp else "spot"
    return getattr(ccxt, name)({"enableRateLimit": True, "options": {"defaultType": dt}})


def _resolve_feed(perp, need=()):
    """First venue in FEED_CHAIN that loads markets AND supports every method in `need`.
    ccxt unifies symbols ("BTC/USDT:USDT", "BTC/USDT"), so swapping venues is transparent.

    Capability matters as much as reachability: kucoinfutures loads markets fine on a
    runner but has no fetchFundingRates, so a load_markets-only probe happily selected a
    venue that then failed every funding call. Probe what the caller will actually use."""
    key = ("perp" if perp else "spot") + ("|" + ",".join(need) if need else "")
    if key in _feed_cache:
        return _feed_cache[key]
    errs = []
    for name in (FEED_CHAIN if perp else SPOT_CHAIN):
        try:
            ex = _mk_feed(name, perp)
            missing = [m for m in need if not ex.has.get(m)]
            if missing:
                errs.append(f"{name}:no-{'+'.join(missing)}")
                continue
            ex.load_markets()
            _feed_cache[key] = ex
            return ex
        except Exception as e:
            errs.append(f"{name}:{type(e).__name__}")
    msg = f"no live {key} feed — tried {', '.join(errs)}"
    FEED_ERRORS.append(msg)
    raise RuntimeError(msg)


def funding_feed():
    """Perp feed guaranteed to support funding-rate queries."""
    return _resolve_feed(True, ("fetchFundingRates", "fetchTickers"))


# Candidate perp venues for CROSS-VENUE strategies, widest-first. binance and okx are both
# unreachable from GitHub-hosted runners, so the old hardcoded
# VENUES = [binance, bybit, okx] left exactly ONE live venue there — and a cross-venue
# strategy with one venue can never form a pair, so basis/xfund sat at zero positions
# forever with no error. Probe what is actually reachable instead of assuming.
VENUE_POOL = [x.strip() for x in os.environ.get(
    "VENUE_POOL", "binance,bybit,okx,gate,bitget,mexc,kucoinfutures").split(",") if x.strip()]
_live_venues_cache = {}


def live_venues(need=("fetchFundingRates",), minimum=2):
    """Venue ids from VENUE_POOL that are reachable AND support `need`, probed once per
    process. Returns [] if fewer than `minimum` survive — callers must treat that as
    "cannot run here", not as "no opportunity found"."""
    key = (tuple(need), minimum)
    if key in _live_venues_cache:
        return _live_venues_cache[key]
    live, errs = [], []
    for name in VENUE_POOL:
        try:
            ex = _mk_feed(name, True)
            if [m for m in need if not ex.has.get(m)]:
                errs.append(f"{name}:unsupported"); continue
            ex.load_markets()
            live.append(name)
        except Exception as e:
            errs.append(f"{name}:{type(e).__name__}")
    if len(live) < minimum:
        FEED_ERRORS.append(f"only {len(live)} live venue(s) {live}, need {minimum} — {', '.join(errs)}")
        live = []
    _live_venues_cache[key] = live
    return live


def binance_perp():
    return _resolve_feed(True, ("fetchTickers",))


def binance_spot():
    return _resolve_feed(False, ("fetchTickers",))


def exch(name):
    return getattr(ccxt, name)({"enableRateLimit": True})


# taker fee per side (fraction of notional). Set FEE_RATE=0 in a bot for a gross sim.
FEES = {"binance": 0.0005, "bybit": 0.0006, "okx": 0.0005, "deribit": 0.0005,
        "gate": 0.0005, "bitget": 0.0006, "mexc": 0.0005, "kucoinfutures": 0.0006}
FEE_DEFAULT = 0.0008   # unknown venue -> assume EXPENSIVE, never cheap: an underestimated
                       # fee invents edge that does not exist, which is the worse error.


def fee(venue):
    """Taker fee per side. Unknown venues are charged the pessimistic default rather than
    raising — a KeyError here killed the whole basis scan the moment the venue pool widened
    beyond the original three (2026-08-12)."""
    return FEES.get(venue, FEE_DEFAULT)


# ── math helpers ─────────────────────────────────────────────────────────────
def annualized_funding(rate: float, interval_hours: float = 8.0) -> float:
    """Per-interval funding rate → annualized (Binance/Bybit/OKX pay every 8h)."""
    return rate * (24.0 / interval_hours) * 365.0


def realized_vol(closes, periods_per_year: float) -> float:
    """Close-to-close annualized realized volatility from a price series."""
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 2:
        return 0.0
    return st.pstdev(rets) * math.sqrt(periods_per_year)


def rolling_z(series) -> float:
    """z-score of the latest point vs the rolling window."""
    if len(series) < 2:
        return 0.0
    m, s = st.mean(series), st.pstdev(series)
    return (series[-1] - m) / s if s > 0 else 0.0


def hedge_ratio(a, b) -> float:
    """OLS slope β of log(a) on log(b) (spread = log a − β·log b)."""
    la = [math.log(x) for x in a]
    lb = [math.log(x) for x in b]
    mb, ma = st.mean(lb), st.mean(la)
    num = sum((x - mb) * (y - ma) for x, y in zip(lb, la))
    den = sum((x - mb) ** 2 for x in lb)
    return num / den if den else 1.0


def log(tag: str, msg: str):
    print(f"{now_iso()}  [{tag}] {msg}", flush=True)


# ── CI alert redirect ────────────────────────────────────────────────────────
def in_github_actions() -> bool:
    return bool(os.environ.get("GITHUB_ACTIONS"))


def gh_notify(msg: str):
    """Redirect a bot's alert to GitHub when running in Actions (no iMessage there):
    appends to the job summary and comments on the tracking issue (ALERT_ISSUE)."""
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a") as f:
                f.write(f"- `{now_iso()}` {msg}\n")
        except OSError:
            pass

    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    issue = os.environ.get("ALERT_ISSUE")
    if not (token and repo and issue):
        return
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues/{issue}/comments",
        data=json.dumps({"body": msg}).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json"},
        method="POST")
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception:
        pass
