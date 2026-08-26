# regime_detector_v1.py - Adaptive regime classifier using available features

import pandas as pd
import numpy as np
from pathlib import Path

FEATURES_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "AVAX/USDT", "SUI/USDT", "ADA/USDT", 
           "NEAR/USDT", "LTC/USDT", "AAVE/USDT", "ATOM/USDT", "OP/USDT", "DOGE/USDT",
           "XRP/USDT", "TRX/USDT", "FIL/USDT", "BCH/USDT", "LINK/USDT", "TON/USDT",
           "BNB/USDT", "UNI/USDT", "ARB/USDT", "DOT/USDT", "INJ/USDT", "APT/USDT"]

TIMEFRAMES = ["30min", "1h", "4h", "12h"]


def load_features(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features") / f"symbol={symbol}" / f"timeframe={timeframe}"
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


def classify_regime_adaptive(df: pd.DataFrame) -> pd.DataFrame:
    """Adaptive regime classifier using available features."""
    df = df.copy()
    
    # Determine available features
    has_vol = "vol_zscore_24h" in df.columns and not df["vol_zscore_24h"].isna().all()
    has_basis_trend = "basis_trend_24h" in df.columns and not df["basis_trend_24h"].isna().all()
    has_funding = "funding_pos_ratio_24h" in df.columns and not df["funding_pos_ratio_24h"].isna().all()
    has_zscore = "zscore_pct_7d" in df.columns and not df["zscore_pct_7d"].isna().all()
    has_basis_pct = "basis_pct_7d" in df.columns and not df["basis_pct_7d"].isna().all()
    
    def classify_row(row):
        # Case 1: Full features available (BTC with basis)
        if has_vol and has_basis_trend and has_funding:
            vol_z = row.get("vol_zscore_24h", np.nan)
            basis_trend = row.get("basis_trend_24h", np.nan)
            funding_pos = row.get("funding_pos_ratio_24h", np.nan)
            
            if pd.isna(vol_z) or pd.isna(basis_trend) or pd.isna(funding_pos):
                return "NEUTRAL"
            
            if vol_z > 0.5 and basis_trend > 0.3 and funding_pos > 0.55:
                return "TRENDING_LONG"
            elif vol_z > 0.5 and basis_trend < -0.3 and funding_pos < 0.45:
                return "TRENDING_SHORT"
            elif vol_z < 0.3 and abs(basis_trend) < 0.2:
                return "MEAN_REVERT_LOW"
            elif vol_z > 0.5 and abs(basis_trend) < 0.2:
                return "MEAN_REVERT_HIGH"
            return "NEUTRAL"
        
        # Case 2: Only correlation features (most altcoins)
        elif has_zscore:
            zscore_pct = row.get("zscore_pct_7d", np.nan)
            if pd.isna(zscore_pct):
                return "NEUTRAL"
            
            if zscore_pct > 0.8:
                return "CORR_EXTREME_HIGH"
            elif zscore_pct < 0.2:
                return "CORR_EXTREME_LOW"
            elif 0.4 < zscore_pct < 0.6:
                return "CORR_MEAN_REVERT"
            return "NEUTRAL"
        
        # Case 3: Only basis percentile
        elif has_basis_pct:
            basis_pct = row.get("basis_pct_7d", np.nan)
            if pd.isna(basis_pct):
                return "NEUTRAL"
            
            if basis_pct > 0.8:
                return "BASIS_HIGH"
            elif basis_pct < 0.2:
                return "BASIS_LOW"
            return "NEUTRAL"
        
        return "NEUTRAL"
    
    df["regime"] = df.apply(classify_row, axis=1)
    return df


def detect_regimes(symbol: str, timeframe: str) -> pd.DataFrame:
    # Load features for all dates
    base = Path("/Users/aryanagarwal/Documents/edge-bots/regime_features") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    
    parts = []
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    
    df = pd.concat(parts, ignore_index=True).sort_values("timestamp")
    df = classify_regime_adaptive(df)
    
    return df[["timestamp", "symbol", "timeframe", "regime", 
               "vol_zscore_24h", "basis_trend_24h", "funding_pos_ratio_24h",
               "zscore_pct_7d", "basis_pct_7d"]]


def build_all_labels():
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    
    for symbol in SYMBOLS:
        for tf in TIMEFRAMES:
            try:
                df = detect_regimes(symbol, tf)
                if df.empty:
                    continue
                
                df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
                for date, group in df.groupby("date"):
                    part_dir = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels") / f"symbol={symbol}" / f"timeframe={tf}" / f"date={date}"
                    part_dir.mkdir(parents=True, exist_ok=True)
                    group.drop(columns=["date"]).to_parquet(part_dir / "data.parquet", index=False)
                
                regime_counts = df["regime"].value_counts().to_dict()
                print(f"Labels for {symbol} {tf}: {regime_counts}")
            except Exception as e:
                print(f"Error {symbol} {tf}: {e}")


if __name__ == "__main__":
    build_all_labels()
