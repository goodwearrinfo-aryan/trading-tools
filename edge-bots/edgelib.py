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
def binance_perp():
    return ccxt.binance({"options": {"defaultType": "future"}, "enableRateLimit": True})


def binance_spot():
    return ccxt.binance({"enableRateLimit": True})


def bybit_perp():
    return ccxt.bybit({"options": {"defaultType": "future"}, "enableRateLimit": True})


def bybit_spot():
    return ccxt.bybit({"enableRateLimit": True})


def okx_perp():
    return ccxt.okx({"options": {"defaultType": "future"}, "enableRateLimit": True})


def okx_spot():
    return ccxt.okx({"enableRateLimit": True})


def deribit_perp():
    return ccxt.deribit({"options": {"defaultType": "future"}, "enableRateLimit": True})


def deribit_spot():
    return ccxt.deribit({"enableRateLimit": True})


def coinbase_spot():
    return ccxt.coinbase({"enableRateLimit": True})


def kraken_spot():
    return ccxt.kraken({"enableRateLimit": True})


def binance_delivery():
    """Binance delivery futures (dated)."""
    return ccxt.binance({"options": {"defaultType": "delivery"}, "enableRateLimit": True})


def exch(name):
    return getattr(ccxt, name)({"enableRateLimit": True})


# Exchange factory with spot/perp support
EXCHANGE_FACTORIES = {
    "binance": {"spot": binance_spot, "perp": binance_perp, "delivery": binance_delivery},
    "bybit": {"spot": bybit_spot, "perp": bybit_perp},
    "okx": {"spot": okx_spot, "perp": okx_perp},
    "deribit": {"spot": deribit_spot, "perp": deribit_perp},
    "coinbase": {"spot": coinbase_spot},
    "kraken": {"spot": kraken_spot},
}


def get_exchange(venue: str, market_type: str = "spot"):
    """Get exchange instance for venue and market type."""
    if venue not in EXCHANGE_FACTORIES:
        raise ValueError(f"Unknown venue: {venue}")
    if market_type not in EXCHANGE_FACTORIES[venue]:
        raise ValueError(f"Market type {market_type} not supported for {venue}")
    return EXCHANGE_FACTORIES[venue][market_type]()


# taker fee per side (fraction of notional). Set FEE_RATE=0 in a bot for a gross sim.
FEES = {
    "binance": 0.0005, 
    "bybit": 0.0006, 
    "okx": 0.0005, 
    "deribit": 0.0005,
    "coinbase": 0.004,   # Coinbase Pro taker fee
    "kraken": 0.0026,    # Kraken taker fee
}


# Venue capabilities for signal routing
VENUE_CAPABILITIES = {
    "binance": {"spot": True, "perp": True, "delivery": True, "funding": True},
    "bybit": {"spot": True, "perp": True, "delivery": False, "funding": True},
    "okx": {"spot": True, "perp": True, "delivery": False, "funding": True},
    "deribit": {"spot": True, "perp": True, "delivery": False, "funding": True},
    "coinbase": {"spot": True, "perp": False, "delivery": False, "funding": False},
    "kraken": {"spot": True, "perp": False, "delivery": False, "funding": False},
}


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
