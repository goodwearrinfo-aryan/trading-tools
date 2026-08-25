"""
Backtest Configuration — Optimized Parameters
All settings for Phase A1 validation backtest.
"""

from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data"
RESULTS_DIR = BASE / "results"

# ============================================================================
# UNIVERSE & LIQUIDITY
# ============================================================================
CORE_SYMBOLS = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX"]
EXTENDED_SYMBOLS = ["DOT", "LINK", "LTC", "BCH", "UNI", "NEAR", "ATOM", "FIL", "TRX", "XLM", "ETC", "APT"]
ALL_SYMBOLS = CORE_SYMBOLS + EXTENDED_SYMBOLS

# Minimum average daily volume (USD) across venues to include symbol
MIN_DAILY_VOLUME_USD = 50_000_000

# Per-channel symbol eligibility
CHANNEL_SYMBOLS = {
    "triangular":       lambda s: s in CORE_SYMBOLS and s != "BTC",  # needs X/BTC pair
    "depeg":            lambda s: True,  # stablecoins handled separately
    "xspot":            lambda s: s in ALL_SYMBOLS,
    "dated_basis":      lambda s: s in CORE_SYMBOLS,  # needs delivery future
    "funding_arb":      lambda s: s in CORE_SYMBOLS,
    "xfund_live":       lambda s: s in CORE_SYMBOLS,
    "basis_dated_live": lambda s: s in CORE_SYMBOLS,
    "graduated":        lambda s: s in CORE_SYMBOLS,
}

STABLECOIN_PAIRS = ["USDC/USDT", "FDUSD/USDT", "TUSD/USDT"]

# ============================================================================
# TIMEFRAMES & LOOKBACK
# ============================================================================
TIMEFRAMES = {
    "core": ["30m", "1h", "4h", "12h"],
    "slow": ["1d"],
    "channel_map": {
        "triangular":    ["30m", "1h"],
        "depeg":         ["30m", "1h"],
        "xspot":         ["30m", "1h"],
        "dated_basis":   ["1h", "4h", "1d"],
        "funding_arb":   ["1h", "4h", "1d"],
        "xfund_live":    ["1h", "4h"],
        "basis_dated_live": ["1h", "4h"],
        "graduated":     [],  # replay from state files
    },
}

LOOKBACK_DAYS = 365
MIN_BARS = {
    "30m": 10000,
    "1h": 5000,
    "4h": 1250,
    "12h": 400,
    "1d": 250,
}

# Walk-forward: 252d train / 63d test / 21d purge (quarterly)
WF_TRAIN_DAYS = 252
WF_TEST_DAYS = 63
WF_PURGE_DAYS = 21

# ============================================================================
# VENUES & PRIORITY
# ============================================================================
VENUE_CONFIG = {
    "binance":    {"spot": True, "perp": True, "delivery": True, "rate_limit": 1200, "priority": 1.0},
    "bybit":      {"spot": True, "perp": True, "delivery": False, "rate_limit": 100, "priority": 0.8},
    "okx":        {"spot": True, "perp": True, "delivery": False, "rate_limit": 20, "priority": 0.7},
    "deribit":    {"spot": True, "perp": True, "delivery": False, "rate_limit": 50, "priority": 0.6},
    "coinbase":   {"spot": True, "perp": False, "delivery": False, "rate_limit": 10, "priority": 0.5},
    "kraken":     {"spot": True, "perp": False, "delivery": False, "rate_limit": 10, "priority": 0.4},
}

VENUE_PRIORITY = {v: c["priority"] for v, c in VENUE_CONFIG.items()}

# Deribit 30m: BTC/ETH only
DERIBIT_30M_SYMBOLS = ["BTC", "ETH"]

# ============================================================================
# SLIPPAGE MODEL (bps = basis points = 0.01%)
# ============================================================================
BASE_SLIPPAGE_BPS = {
    "binance":  5.5,
    "bybit":    7.0,
    "okx":      6.0,
    "deribit":  7.0,
    "coinbase": 45.0,
    "kraken":   29.0,
}

CHANNEL_SLIPPAGE_MULT = {
    "funding_arb":       4.0,  # 4 legs (2 spot + 2 perp)
    "triangular":        2.0,  # 3 legs
    "xspot":             2.0,  # 2 legs
    "dated_basis":       2.0,  # 2 legs (spot + delivery)
    "depeg":             1.0,
    "xfund_live":        2.0,
    "basis_dated_live":  2.0,
    "graduated":         1.0,
}

def estimate_slippage_bps(channel: str, venue: str) -> float:
    """Total slippage in basis points for a channel on a venue."""
    base = BASE_SLIPPAGE_BPS.get(venue, 10.0)
    mult = CHANNEL_SLIPPAGE_MULT.get(channel, 1.0)
    return base * mult

# ============================================================================
# FUNDING RECONSTRUCTION
# ============================================================================
FUNDING_RECONSTRUCT = True
FUNDING_VALIDATE_CORR = 0.8  # min correlation implied vs actual on overlap
FUNDING_PERIODS_PER_DAY = 3  # 8h intervals

# ============================================================================
# PERSISTENCE GATE (channel-specific)
# ============================================================================
PERSIST_MIN = {
    "triangular":        1,
    "depeg":             2,
    "xspot":             2,
    "dated_basis":       4,
    "funding_arb":       3,
    "xfund_live":        4,
    "basis_dated_live":  5,
    "graduated":         999,  # N/A
}

# ============================================================================
# NOTIONAL & SIZING
# ============================================================================
PAPER_EQUITY = 100_000  # $100k paper equity
KELLY_FRACTION = 0.5

MAX_NOTIONAL = {
    "funding_arb":       50_000,
    "dated_basis":       50_000,
    "triangular":        10_000,
    "xspot":             20_000,
    "depeg":             10_000,
    "xfund_live":        30_000,
    "basis_dated_live":  20_000,
    "graduated":         100_000,
}

MIN_DEPTH = 5000  # minimum depth per leg (USD)
MIN_NET = 0.0010  # minimum net edge (10 bps)
MAX_HOLD_DAYS = 3.0

# ============================================================================
# KILL THRESHOLDS (Tiered)
# ============================================================================
KILL_THRESHOLDS = {
    "core": {
        "psr_min": 0.95,
        "sharpe_min": 1.0,
        "trades_min": 100,
        "expectancy_min": 5.0,  # $/trade
        "profit_factor_min": 1.3,
        "max_drawdown_max": -0.15,
        "winning_months_min": 0.55,
    },
    "exploratory": {
        "psr_min": 0.7,
        "sharpe_min": 0.75,
        "trades_min": 50,
        "expectancy_min": 0.0,
        "profit_factor_min": 1.15,
        "max_drawdown_max": -0.25,
        "winning_months_min": 0.50,
    },
}

CHANNEL_TIER = {
    "funding_arb":       "core",
    "dated_basis":       "core",
    "triangular":        "exploratory",
    "depeg":             "exploratory",
    "xspot":             "exploratory",
    "xfund_live":        "exploratory",
    "basis_dated_live":  "exploratory",
    "graduated":         "exploratory",
}

# ============================================================================
# ML VALIDATION (walk-forward)
# ============================================================================
ML_APPLICABLE_CHANNELS = {"funding_arb", "dated_basis", "xfund_live", "basis_dated_live"}

WF_RETRAIN_EVERY_BARS = 168  # weekly at 1h
ML_TRAIN_SPLIT = 0.7
ML_FEATURE_COLS = [
    "funding_z_12", "funding_z_48", "funding_z_288",
    "basis_z_12", "basis_z_48", "basis_z_288",
    "basis_days", "days_to_expiry_norm", "is_roll_period",
    "sin_hour", "cos_hour", "sin_dow", "cos_dow",
    "asia_session", "london_session", "ny_session",
    "vol_24h", "trend_1h",
    "btc_corr", "eth_corr",
]

ML_TARGET_COL = "next_bar_pnl_positive"  # binary

ML_OOS_THRESHOLDS = {
    "precision_min": 0.55,
    "hit_rate_min": 0.52,
    "ic_min": 0.05,
    "psr_min": 0.5,
}

# ============================================================================
# DATA PATHS
# ============================================================================
# Partitioning: data/{market_type}/{symbol}/{timeframe}/date=YYYY-MM-DD/data.parquet
MARKET_TYPES = ["spot", "perp", "delivery", "funding"]

# ============================================================================
# OUTPUT
# ============================================================================
OUTPUT_FORMATS = {
    "data": "parquet",
    "trades": "csv",
    "metrics": "json",
    "report": "md",
    "plots": "png",
    "weights": "json",
    "config": "yaml",
}

# ============================================================================
# RATE LIMITING & CHECKPOINT
# ============================================================================
CHECKPOINT_FILE = BASE / "fetch_checkpoint.json"
RATE_LIMIT_SEMAPHORES = {v: c["rate_limit"] for v, c in VENUE_CONFIG.items()}
MAX_CONCURRENT_REQUESTS = 5
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2.0

# ============================================================================
# LOGGING
# ============================================================================
LOG_LEVEL = "INFO"
LOG_FILE = BASE / "backtest.log"