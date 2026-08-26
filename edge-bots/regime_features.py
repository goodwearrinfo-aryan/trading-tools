# regime_features.py - Build regime features from signal panel (adaptive, skip low data)

import pandas as pd
import numpy as np
from pathlib import Path

PANEL_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "AVAX/USDT", "SUI/USDT", "ADA/USDT", 
           "NEAR/USDT", "LTC/USDT", "AAVE/USDT", "ATOM/USDT", "OP/USDT", "DOGE/USDT",
           "XRP/USDT", "TRX/USDT", "FIL/USDT", "BCH/USDT", "LINK/USDT", "TON/USDT",
           "BNB/USDT", "UNI/USDT", "ARB/USDT", "DOT/USDT", "INJ/USDT", "APT/USDT"]

TIMEFRAMES = ["30min", "1h", "4h", "12h"]
TF_BARS_PER_DAY = {"30min": 48, "1h": 24, "4h": 6, "12h": 2}
MIN_BARS = {"30min": 15, "1h": 10, "4h": 8, "12h": 5}  # minimum bars for meaningful features


def load_panel(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True).sort_values("timestamp")


def compute_realized_vol(df: pd.DataFrame, window_bars: int) -> pd.Series:
    if "basis_basis" in df.columns:
        basis = pd.to_numeric(df["basis_basis"], errors="coerce")
        ret = basis.diff()
        vol = ret.rolling(window_bars, min_periods=max(3, window_bars//3)).std()
        return vol * np.sqrt(365 * 24)
    return pd.Series(index=df.index, dtype=float)


def compute_basis_trend(df: pd.DataFrame, window_bars: int) -> pd.Series:
    if "basis_ann_basis" not in df.columns:
        return pd.Series(index=df.index, dtype=float)
    
    ann_basis = pd.to_numeric(df["basis_ann_basis"], errors="coerce")
    
    def slope(x):
        if len(x) < 3:
            return np.nan
        x_vals = np.arange(len(x))
        return np.polyfit(x_vals, x, 1)[0]
    
    return ann_basis.rolling(window_bars, min_periods=max(3, window_bars//3)).apply(slope, raw=True)


def compute_funding_pos_ratio(df: pd.DataFrame, window_bars: int) -> pd.Series:
    if "funding_ann_rate" in df.columns:
        funding = pd.to_numeric(df["funding_ann_rate"], errors="coerce")
    elif "funding_rate" in df.columns:
        funding = pd.to_numeric(df["funding_rate"], errors="coerce")
    else:
        return pd.Series(index=df.index, dtype=float)
    
    return funding.rolling(window_bars, min_periods=max(3, window_bars//3)).apply(
        lambda x: (x > 0).mean() if len(x) > 0 else np.nan, raw=False
    )


def compute_spread_pct(df: pd.DataFrame, window_bars: int) -> pd.Series:
    if "spread_ann_spread" in df.columns:
        spread = pd.to_numeric(df["spread_ann_spread"], errors="coerce")
        return spread.rolling(window_bars, min_periods=max(5, window_bars//2)).rank(pct=True)
    return pd.Series(index=df.index, dtype=float)


def build_regime_features(symbol: str, timeframe: str) -> pd.DataFrame:
    df = load_panel(symbol, timeframe)
    if df.empty:
        return pd.DataFrame()
    
    # Check minimum data
    min_bars = MIN_BARS.get(timeframe, 10)
    if len(df) < min_bars:
        return pd.DataFrame()
    
    # Ensure numeric
    for col in ["basis_basis", "basis_ann_basis", "basis_days", "correlation_zscore"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    
    data_len = len(df)
    bars_per_day = TF_BARS_PER_DAY.get(timeframe, 24)
    
    # Adaptive windows
    window_24h = min(24 * bars_per_day, data_len - 1)
    window_7d = min(7 * 24 * bars_per_day, data_len - 1)
    
    if window_24h < 3 or window_7d < 3:
        return pd.DataFrame()
    
    # Volatility (24h and 7d)
    df["vol_24h"] = compute_realized_vol(df, window_24h)
    df["vol_7d"] = compute_realized_vol(df, window_7d)
    
    # Vol z-score (24h vs 7d median/mad)
    vol_24h = df["vol_24h"]
    mp_7d = max(5, min(window_7d // 3, len(df) // 3))
    vol_7d_median = df["vol_24h"].rolling(window_7d, min_periods=mp_7d).median()
    vol_7d_mad = df["vol_24h"].rolling(window_7d, min_periods=mp_7d).apply(
        lambda x: np.median(np.abs(x - np.median(x))) if len(x) > 0 else np.nan, raw=True
    )
    df["vol_zscore_24h"] = (df["vol_24h"] - vol_7d_median) / vol_7d_mad.clip(lower=1e-6)
    
    # Basis trend (24h slope)
    df["basis_trend_24h"] = compute_basis_trend(df, window_24h)
    
    # Funding positive ratio (24h)
    df["funding_pos_ratio_24h"] = compute_funding_pos_ratio(df, window_24h)
    
    # Spread percentile (7d)
    df["spread_pct_7d"] = compute_spread_pct(df, window_7d)
    
    # Correlation zscore percentile (7d)
    if "correlation_zscore" in df.columns:
        df["zscore_pct_7d"] = pd.to_numeric(df["correlation_zscore"], errors="coerce").rolling(
            window_7d, min_periods=max(5, mp_7d)
        ).rank(pct=True)
    
    # Basis level percentile (7d)
    if "basis_ann_basis" in df.columns:
        df["basis_pct_7d"] = pd.to_numeric(df["basis_ann_basis"], errors="coerce").rolling(
            window_7d, min_periods=max(5, mp_7d)
        ).rank(pct=True)
    
    return df


def build_all_features():
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    
    for symbol in SYMBOLS:
        for tf in TIMEFRAMES:
            try:
                df = build_regime_features(symbol, tf)
                if df.empty:
                    continue
                
                df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
                for date, group in df.groupby("date"):
                    part_dir = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features") / f"symbol={symbol}" / f"timeframe={tf}" / f"date={date}"
                    part_dir.mkdir(parents=True, exist_ok=True)
                    group.drop(columns=["date"]).to_parquet(part_dir / "data.parquet", index=False)
                print(f"Built features for {symbol} {tf}: {len(df)} rows")
            except Exception as e:
                print(f"Error {symbol} {tf}: {e}")


if __name__ == "__main__":
    build_all_features()
