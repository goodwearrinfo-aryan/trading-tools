# signal_panel_builder.py

import pandas as pd
import numpy as np
from pathlib import Path

SIGNAL_TYPES = ["basis", "funding", "cross_venue_spread", "correlation", "hedge_signal"]
TIMEFRAMES = ["30min", "1h", "4h", "12h"]

INPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/ml_data")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)


def load_signal(signal_type: str) -> pd.DataFrame:
    """Load all partitions for a signal type, return combined DataFrame."""
    parts = []
    for d in sorted(INPUT_BASE.glob("date=*")):
        f = d / f"{signal_type}.parquet"
        if f.exists():
            try:
                df = pd.read_parquet(f)
                parts.append(df)
            except Exception as e:
                print(f"Warning: Failed to load {f}: {e}")
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)


def normalize_symbol(df: pd.DataFrame, signal_type: str) -> pd.DataFrame:
    """Map various symbol columns to unified 'symbol' column (e.g., 'BTC/USDT')."""
    if signal_type == "basis":
        df = df.rename(columns={"sym": "symbol"})
        df["symbol"] = df["symbol"].apply(lambda x: x.split("/")[0] + "/USDT" if "/" in x else x)
    elif signal_type == "correlation":
        df = df.rename(columns={"pair": "symbol"})
        df["symbol"] = df["symbol"].apply(
            lambda x: x.split("~")[0] + "/USDT" if "~" in x else x
        )
    elif signal_type in ["funding", "cross_venue_spread", "hedge_signal"]:
        if "sym" in df.columns:
            df = df.rename(columns={"sym": "symbol"})
    return df


def extract_payload_cols(df: pd.DataFrame, signal_type: str) -> pd.DataFrame:
    """Extract relevant payload columns per signal type."""
    base_cols = ["timestamp", "symbol"]
    
    if signal_type == "basis":
        payload_cols = ["basis", "ann_basis", "days"]
    elif signal_type == "funding":
        payload_cols = ["ann_rate", "venue"]
    elif signal_type == "cross_venue_spread":
        payload_cols = ["ann_spread", "hi", "lo"]
    elif signal_type == "correlation":
        payload_cols = ["zscore", "correlation", "pair"]
    elif signal_type == "hedge_signal":
        payload_cols = ["hedge_type", "weight", "reason", "primary", "hedge"]
    else:
        payload_cols = []
    
    rename_map = {c: f"{signal_type}_{c}" for c in payload_cols}
    keep_cols = base_cols + [c for c in df.columns if c in payload_cols]
    df = df[keep_cols].rename(columns=rename_map)
    return df


def resample_to_timeframes(df: pd.DataFrame, symbol: str) -> dict:
    """Resample single-symbol DataFrame to 4 timeframes using last observation."""
    if df.empty:
        return {}
    
    df = df.set_index("timestamp").sort_index()
    df = df[df["symbol"] == symbol].drop(columns=["symbol"])
    
    result = {}
    for tf in TIMEFRAMES:
        try:
            resampled = df.resample(tf).last()
            resampled = resampled.ffill(limit=3)
            resampled = resampled.reset_index()
            resampled["symbol"] = symbol
            resampled["timeframe"] = tf
            result[tf] = resampled
        except Exception as e:
            print(f"Warning: Resample {symbol} {tf} failed: {e}")
            result[tf] = pd.DataFrame()
    return result


def write_partitioned(df: pd.DataFrame, symbol: str, tf: str):
    """Write DataFrame partitioned by date."""
    if df.empty:
        return
    
    df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
    for date, group in df.groupby("date"):
        part_dir = OUTPUT_BASE / f"symbol={symbol}" / f"timeframe={tf}" / f"date={date}"
        part_dir.mkdir(parents=True, exist_ok=True)
        out_file = part_dir / "data.parquet"
        group.drop(columns=["date"]).to_parquet(out_file, index=False)


def main():
    print("Building signal panel...")
    
    # Load all signals
    signal_dfs = {}
    for sig_type in SIGNAL_TYPES:
        print(f"  Loading {sig_type}...")
        df = load_signal(sig_type)
        if not df.empty:
            df = normalize_symbol(df, sig_type)
            df = extract_payload_cols(df, sig_type)
            signal_dfs[sig_type] = df
            print(f"    {len(df)} rows, symbols: {df['symbol'].unique()}")
        else:
            signal_dfs[sig_type] = pd.DataFrame()
            print(f"    (empty)")
    
    # Merge all signals on (timestamp, symbol)
    print("  Merging signals...")
    merged = None
    for sig_type, df in signal_dfs.items():
        if df.empty:
            continue
        if merged is None:
            merged = df
        else:
            merged = pd.merge(merged, df, on=["timestamp", "symbol"], how="outer")
    
    if merged is None:
        print("No data to process")
        return
    
    merged["timestamp"] = pd.to_datetime(merged["timestamp"], utc=True)
    merged = merged.sort_values(["symbol", "timestamp"])
    
    # Get unique symbols from merged data
    symbols = sorted(merged["symbol"].unique())
    print(f"  Found symbols: {symbols}")
    
    # Resample and write per symbol/timeframe
    for symbol in symbols:
        print(f"  Processing {symbol}...")
        tf_dfs = resample_to_timeframes(merged, symbol)
        for tf, df in tf_dfs.items():
            if not df.empty:
                write_partitioned(df, symbol, tf)
    
    print("Done.")


def load_signal(signal_type: str) -> pd.DataFrame:
    """Load all partitions for a signal type, return combined DataFrame."""
    parts = []
    for d in sorted(INPUT_BASE.glob("date=*")):
        f = d / f"{signal_type}.parquet"
        if f.exists():
            try:
                df = pd.read_parquet(f)
                parts.append(df)
            except Exception as e:
                print(f"Warning: Failed to load {f}: {e}")
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True)


SIGNAL_TYPES = ["basis", "funding", "cross_venue_spread", "correlation", "hedge_signal"]
TIMEFRAMES = ["30min", "1h", "4h", "12h"]

INPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/ml_data")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)


def normalize_symbol(df: pd.DataFrame, signal_type: str) -> pd.DataFrame:
    """Map various symbol columns to unified 'symbol' column (e.g., 'BTC/USDT')."""
    if signal_type == "basis":
        df = df.rename(columns={"sym": "symbol"})
        df["symbol"] = df["symbol"].apply(lambda x: x.split("/")[0] + "/USDT" if "/" in x else x)
    elif signal_type == "correlation":
        df = df.rename(columns={"pair": "symbol"})
        df["symbol"] = df["symbol"].apply(
            lambda x: x.split("~")[0] + "/USDT" if "~" in x else x
        )
    elif signal_type in ["funding", "cross_venue_spread", "hedge_signal"]:
        if "sym" in df.columns:
            df = df.rename(columns={"sym": "symbol"})
    return df


def extract_payload_cols(df: pd.DataFrame, signal_type: str) -> pd.DataFrame:
    """Extract relevant payload columns per signal type."""
    base_cols = ["timestamp", "symbol"]
    
    if signal_type == "basis":
        payload_cols = ["basis", "ann_basis", "days"]
    elif signal_type == "funding":
        payload_cols = ["ann_rate", "venue"]
    elif signal_type == "cross_venue_spread":
        payload_cols = ["ann_spread", "hi", "lo"]
    elif signal_type == "correlation":
        payload_cols = ["zscore", "correlation", "pair"]
    elif signal_type == "hedge_signal":
        payload_cols = ["hedge_type", "weight", "reason", "primary", "hedge"]
    else:
        payload_cols = []
    
    rename_map = {c: f"{signal_type}_{c}" for c in payload_cols}
    keep_cols = base_cols + [c for c in df.columns if c in payload_cols]
    df = df[keep_cols].rename(columns=rename_map)
    return df


if __name__ == "__main__":
    main()
