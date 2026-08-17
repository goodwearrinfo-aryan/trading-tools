"""ML Feature Builder — pure functions for walk-forward feature engineering."""

import json
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple
from pathlib import Path


def rolling_stats(series: pd.Series, windows: List[int], prefix: str) -> pd.DataFrame:
    """Compute rolling mean, std, z-score, skew for given windows. Uses shift(1) for leakage safety."""
    feats = pd.DataFrame(index=series.index)
    for w in windows:
        rolled = series.rolling(w, min_periods=max(3, w//3))
        feats[f"{prefix}_mean_{w}"] = rolled.mean().shift(1)
        feats[f"{prefix}_std_{w}"] = rolled.std().shift(1)
        feats[f"{prefix}_z_{w}"] = ((series - rolled.mean()) / rolled.std()).shift(1)
        feats[f"{prefix}_skew_{w}"] = rolled.skew().shift(1)
    return feats


def rolling_trend(series: pd.Series, window: int, prefix: str) -> pd.Series:
    """Rolling linear regression slope (trend). Shifted for leakage safety."""
    def slope(x):
        if len(x) < 3:
            return np.nan
        x_vals = np.arange(len(x))
        return np.polyfit(x_vals, x, 1)[0]
    rolled = series.rolling(window, min_periods=3).apply(slope, raw=True)
    return rolled.shift(1).rename(f"{prefix}_trend_{window}")


def regime_flags(series: pd.Series, threshold: float, window: int, prefix: str) -> pd.DataFrame:
    """Binary regime flags: proportion of time above/below threshold."""
    feats = pd.DataFrame(index=series.index)
    rolled = series.rolling(window, min_periods=window//2)
    feats[f"{prefix}_above_{threshold}_{window}"] = (rolled.apply(
        lambda x: (x > threshold).mean() if len(x) > 0 else np.nan, raw=False
    ).shift(1))
    feats[f"{prefix}_below_{threshold}_{window}"] = (rolled.apply(
        lambda x: (x < -threshold).mean() if len(x) > 0 else np.nan, raw=False
    ).shift(1))
    return feats


def time_features(timestamps: pd.DatetimeIndex) -> pd.DataFrame:
    """Cyclical time encodings + session flags."""
    feats = pd.DataFrame(index=timestamps)
    hour = timestamps.hour + timestamps.minute / 60
    feats["sin_hour"] = np.sin(2 * np.pi * hour / 24)
    feats["cos_hour"] = np.cos(2 * np.pi * hour / 24)
    feats["sin_dow"] = np.sin(2 * np.pi * timestamps.dayofweek / 7)
    feats["cos_dow"] = np.cos(2 * np.pi * timestamps.dayofweek / 7)
    feats["asia_session"] = ((hour >= 0) & (hour < 8)).astype(int)
    feats["london_session"] = ((hour >= 8) & (hour < 16)).astype(int)
    feats["ny_session"] = ((hour >= 13) & (hour < 21)).astype(int)
    return feats


def expiry_features(days_to_expiry: pd.Series) -> pd.DataFrame:
    """Normalized expiry features."""
    feats = pd.DataFrame(index=days_to_expiry.index)
    feats["days_to_expiry"] = days_to_expiry
    feats["days_to_expiry_norm"] = days_to_expiry.clip(0, 180) / 180
    feats["is_roll_period"] = (days_to_expiry <= 14).astype(int)
    feats["is_front_week"] = (days_to_expiry <= 7).astype(int)
    return feats


def cross_asset_features(btc_series: pd.Series, eth_series: pd.Series, window: int, prefix: str) -> pd.DataFrame:
    """BTC-ETH cross features: correlation, spread, ratio."""
    feats = pd.DataFrame(index=btc_series.index)
    corr = btc_series.rolling(window, min_periods=window//2).corr(eth_series).shift(1)
    feats[f"{prefix}_corr_{window}"] = corr
    spread = (btc_series - eth_series).shift(1)
    feats[f"{prefix}_spread"] = spread
    feats[f"{prefix}_spread_z_{window}"] = ((spread - spread.rolling(window).mean()) / 
                                             spread.rolling(window).std()).shift(1)
    ratio = (btc_series / eth_series.replace(0, np.nan)).shift(1)
    feats[f"{prefix}_ratio"] = ratio
    return feats


def portfolio_heat(open_positions: pd.Series, max_open: int = 10) -> pd.Series:
    """Portfolio heat: fraction of max positions utilized."""
    return (open_positions / max_open).clip(0, 1).rename("portfolio_heat")


def load_parquet_data(days: int = 30, base_path: str = "/Users/aryanagarwal/Documents/edge-bots/ml_data") -> tuple:
    """Load signal bus parquet data partitioned by date."""
    base = Path(base_path)
    if not base.exists():
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)
    all_dates = sorted([d.name for d in base.iterdir() if d.is_dir() and d.name.startswith("date=")])
    
    funding_parts, basis_parts, spreads_parts, hedges_parts = [], [], [], []
    
    for d in all_dates:
        date_str = d.replace("date=", "")
        try:
            date_ts = pd.Timestamp(date_str, tz="UTC")
        except:
            continue
        if date_ts < cutoff:
            continue
        
        part_dir = base / d
        for sig_type, parts_list in [("funding", funding_parts), ("basis", basis_parts), 
                                      ("cross_venue_spread", spreads_parts), ("hedge_signal", hedges_parts)]:
            f = part_dir / f"{sig_type}.parquet"
            if f.exists():
                try:
                    parts_list.append(pd.read_parquet(f))
                except Exception as e:
                    print(f"Error reading {f}: {e}")
    
    funding_df = pd.concat(funding_parts, ignore_index=True) if funding_parts else pd.DataFrame()
    basis_df = pd.concat(basis_parts, ignore_index=True) if basis_parts else pd.DataFrame()
    spreads_df = pd.concat(spreads_parts, ignore_index=True) if spreads_parts else pd.DataFrame()
    hedges_df = pd.concat(hedges_parts, ignore_index=True) if hedges_parts else pd.DataFrame()
    
    def normalize_df(df):
        if df.empty:
            return df
        if "sym" in df.columns:
            df = df.rename(columns={"sym": "symbol"})
            df["symbol"] = df["symbol"].apply(lambda x: x.split("/")[0] + "/USDT" if "/" in x else x)
        if "pair" in df.columns:
            df = df.rename(columns={"pair": "symbol"})
            df["symbol"] = df["symbol"].apply(lambda x: x.split("~")[0] + "/USDT" if "~" in x else x)
        return df
    
    funding_df = normalize_df(funding_df)
    basis_df = normalize_df(basis_df)
    spreads_df = normalize_df(spreads_df)
    hedges_df = normalize_df(hedges_df)
    
    for df in [funding_df, basis_df, spreads_df, hedges_df]:
        if not df.empty and "timestamp" in df.columns:
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df.sort_values("timestamp").reset_index(drop=True)
    
    return funding_df, basis_df, spreads_df, hedges_df


def load_signal_panel(days: int = 30, base_path: str = "/Users/aryanagarwal/Documents/edge-bots/signal_panel") -> pd.DataFrame:
    """Load unified signal panel from partitioned parquet."""
    base = Path(base_path)
    if not base.exists():
        return pd.DataFrame()
    
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)
    parts = []
    
    for sym_dir in base.glob("symbol=*"):
        for tf_dir in sym_dir.glob("timeframe=*"):
            for date_dir in tf_dir.glob("date=*"):
                date_str = date_dir.name.replace("date=", "")
                try:
                    date_ts = pd.Timestamp(date_str, tz="UTC")
                except:
                    continue
                if date_ts < cutoff:
                    continue
                f = date_dir / "data.parquet"
                if f.exists():
                    try:
                        parts.append(pd.read_parquet(f))
                    except Exception as e:
                        print(f"Error reading {f}: {e}")
    
    if not parts:
        return pd.DataFrame()
    
    df = pd.concat(parts, ignore_index=True)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df.sort_values(["symbol", "timestamp"]).reset_index(drop=True)


def extract_labels_from_states(base_path: str = "/Users/aryanagarwal/edge-bots-live") -> pd.DataFrame:
    """Parse closed trades from all bot state files."""
    base = Path(base_path)
    bot_files = list(base.glob("*_state_*.json"))
    
    rows = []
    for f in bot_files:
        try:
            with open(f) as fp:
                state = json.load(fp)
        except Exception as e:
            print(f"Error loading {f}: {e}")
            continue
        
        # Extract bot name and timeframe from filename
        # format: {bot}_state_{tf}.json
        stem = f.stem
        parts = stem.replace("_state_", "|").split("|")
        if len(parts) != 2:
            continue
        bot, timeframe = parts
        
        for trade in state.get("closed", []):
            # Handle different trade formats across bots
            if bot == "funding":
                sym = trade.get("sym", "").split(":")[0]
                ts_str = trade.get("ts")
            elif bot == "pairs":
                sym = trade.get("pair", "").split("~")[0] + "/USDT"
                ts_str = trade.get("ts")
            elif bot in ["basis_dated", "term_structure", "xfund"]:
                sym = trade.get("ccy", "BTC") + "/USDT"
                ts_str = trade.get("ts")
            else:
                sym = "BTC/USDT"
                ts_str = trade.get("ts")
            
            if not ts_str:
                continue
            
            try:
                entry_time = pd.Timestamp(ts_str, tz="UTC")
            except:
                continue
            
            held_h = trade.get("held_h", 1.0)
            rows.append({
                "symbol": sym,
                "entry_time": entry_time,
                "exit_time": entry_time + pd.Timedelta(hours=trade.get("held_h", 1.0)),
                "pnl": trade.get("pnl", 0),
                "net_apy": trade.get("entry_net_apy", trade.get("exit_net_apy", trade.get("ann_entry", trade.get("ann_exit", 0)))),
                "timeframe": timeframe,
                "bot": bot,
            })
    
    if not rows:
        return pd.DataFrame()
    
    df = pd.DataFrame(rows)
    df = df.sort_values("entry_time").reset_index(drop=True)
    return df


def normalize_symbol_for_features(sym: str) -> str:
    """Map trade symbols to feature symbols (e.g., BTC/USDT:USDT -> BTC/USDT)."""
    if "~" in sym:  # pairs format
        return sym.split("~")[0] + "/USDT"
    if ":" in sym:  # perp format
        return sym.split(":")[0]
    if sym in ["BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "LTC", 
               "ARB", "OP", "APT", "INJ", "FIL", "DOT", "NEAR", "UNI", "SUI", "TON",
               "TRX", "BCH", "LTC", "ATOM", "MATIC", "WLD"]:
        return sym + "/USDT"
    return sym


def build_features(
    funding_df: pd.DataFrame,
    basis_df: pd.DataFrame,
    ohlcv_df: pd.DataFrame,
    spreads_df: Optional[pd.DataFrame] = None,
    hedges_df: Optional[pd.DataFrame] = None,
    regime_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Main feature builder. Returns DataFrame with features per (symbol, timestamp).
    All inputs must be sorted by timestamp.
    """
    if funding_df.empty and basis_df.empty:
        return pd.DataFrame()
    
    # Pivot to wide format: timestamp x symbol
    funding_wide = pd.DataFrame()
    if not funding_df.empty:
        funding_wide = funding_df.pivot_table(index="timestamp", columns="symbol", values="ann_rate", aggfunc="last")
    
    basis_wide = pd.DataFrame()
    if not basis_df.empty:
        basis_wide = basis_df.pivot_table(index="timestamp", columns="symbol", values="ann_basis", aggfunc="last")
    
    days_wide = pd.DataFrame()
    if not basis_df.empty:
        days_wide = basis_df.pivot_table(index="timestamp", columns="symbol", values="days", aggfunc="last")
    
    spreads_wide = pd.DataFrame()
    if spreads_df is not None and not spreads_df.empty:
        spreads_wide = spreads_df.pivot_table(index="timestamp", columns="symbol", values="ann_spread", aggfunc="last")
    
    hedges_wide = pd.DataFrame()
    if hedges_df is not None and not hedges_df.empty:
        hedges_wide = hedges_df.pivot_table(index="timestamp", columns="symbol", values="weight", aggfunc="last")
    
    regime_wide = pd.DataFrame()
    if regime_df is not None and not regime_df.empty:
        regime_wide = regime_df.pivot_table(index="timestamp", columns="symbol", values="regime", aggfunc="last")
    
    # Align indices
    all_symbols = sorted(set(funding_wide.columns) | set(basis_wide.columns) | set(spreads_wide.columns))
    idx = funding_wide.index.union(basis_wide.index).union(spreads_wide.index).sort_values()
    
    funding_wide = funding_wide.reindex(idx)[all_symbols] if not funding_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    basis_wide = basis_wide.reindex(idx)[all_symbols] if not basis_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    days_wide = days_wide.reindex(idx)[all_symbols] if not days_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    spreads_wide = spreads_wide.reindex(idx)[all_symbols] if not spreads_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    hedges_wide = hedges_wide.reindex(idx)[all_symbols] if not hedges_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    regime_wide = regime_wide.reindex(idx)[all_symbols] if not regime_wide.empty else pd.DataFrame(index=idx, columns=all_symbols)
    
    # Forward fill (max 12 periods = 1h for 5-min data)
    funding_wide = funding_wide.ffill(limit=12)
    basis_wide = basis_wide.ffill(limit=12)
    days_wide = days_wide.ffill(limit=12)
    spreads_wide = spreads_wide.ffill(limit=12)
    hedges_wide = hedges_wide.ffill(limit=12)
    regime_wide = regime_wide.ffill(limit=12)
    
    feature_frames = []
    
    for sym in all_symbols:
        sym_feats = pd.DataFrame(index=idx)
        sym_feats["symbol"] = sym
        
        # Funding features
        if sym in funding_wide.columns:
            f = funding_wide[sym].dropna()
            if len(f) > 10:
                sym_feats = sym_feats.join(rolling_stats(f, [12, 48, 288], f"funding_{sym}"))
                sym_feats = sym_feats.join(rolling_trend(f, 48, f"funding_{sym}"))
                sym_feats = sym_feats.join(regime_flags(f, 0.01, 288, f"funding_{sym}"))
        
        # Basis features
        if sym in basis_wide.columns:
            b = basis_wide[sym].dropna()
            if len(b) > 10:
                sym_feats = sym_feats.join(rolling_stats(b, [12, 48, 288], f"basis_{sym}"))
                sym_feats = sym_feats.join(rolling_trend(b, 48, f"basis_{sym}"))
                sym_feats = sym_feats.join(regime_flags(b, 0.01, 288, f"basis_{sym}"))
        
        # Days to expiry features
        if sym in days_wide.columns:
            d = days_wide[sym].dropna()
            if len(d) > 0:
                sym_feats = sym_feats.join(expiry_features(d))
        
        # Cross-asset (BTC-ETH)
        if "BTC/USDT" in funding_wide.columns and "ETH/USDT" in funding_wide.columns:
            sym_feats = sym_feats.join(cross_asset_features(
                funding_wide["BTC/USDT"], funding_wide["ETH/USDT"], 288, "funding_btc_eth"
            ))
            if "BTC/USDT" in basis_wide.columns and "ETH/USDT" in basis_wide.columns:
                sym_feats = sym_feats.join(cross_asset_features(
                    basis_wide["BTC/USDT"], basis_wide["ETH/USDT"], 288, "basis_btc_eth"
                ))
        
        # Spread features
        if sym in spreads_wide.columns:
            s = spreads_wide[sym].dropna()
            if len(s) > 10:
                sym_feats = sym_feats.join(rolling_stats(s, [12, 48, 288], f"spread_{sym}"))
        
        # Hedge signals
        if sym in hedges_wide.columns:
            h = hedges_wide[sym].dropna()
            if len(h) > 5:
                sym_feats = sym_feats.join(rolling_stats(h, [12, 48, 288], f"hedge_{sym}"))
        
        # Regime features (one-hot)
        if sym in regime_wide.columns:
            r = regime_wide[sym].dropna()
            if len(r) > 5:
                for regime_val in ["TRENDING_LONG", "TRENDING_SHORT", "MEAN_REVERT_LOW", "MEAN_REVERT_HIGH", 
                                   "CORR_MEAN_REVERT", "CORR_EXTREME_HIGH", "CORR_EXTREME_LOW",
                                   "BASIS_HIGH", "BASIS_LOW"]:
                    sym_feats[f"regime_{regime_val}"] = (r == regime_val).astype(int).reindex(idx, method="ffill").fillna(0)
        
        # Time features
        sym_feats = sym_feats.join(time_features(idx))
        
        feature_frames.append(sym_feats)
    
    result = pd.concat(feature_frames).sort_index()
    return result


def make_labels(
    trades_df: pd.DataFrame,
    features_df: pd.DataFrame,
    horizon: str = "trade_close"
) -> pd.DataFrame:
    """
    Create labels by joining trades to features at entry_time.
    Returns DataFrame with features + label (1 if pnl>0 else 0).
    """
    if trades_df.empty or features_df.empty:
        return pd.DataFrame()
    
    # Ensure trades have entry_time as index
    trades_df = trades_df.set_index("entry_time")
    
    # Map trade symbols to feature symbols
    def map_symbol(sym):
        if "~" in sym:  # pairs
            return sym.split("~")[0] + "/USDT"
        if ":" in sym:  # perp
            return sym.split(":")[0]
        if sym in ["BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "LTC", 
                   "ARB", "OP", "APT", "INJ", "FIL", "DOT", "NEAR", "UNI", "SUI", "TON",
                   "TRX", "BCH", "LTC", "ATOM", "MATIC", "WLD"]:
            return sym + "/USDT"
        return sym
    
    trades_df = trades_df.copy()
    trades_df["feature_symbol"] = trades_df["symbol"].apply(map_symbol)
    
    # Filter to only trades with matching feature symbols
    feature_symbols = set()
    if "symbol" in features_df.columns:
        feature_symbols = set(features_df["symbol"].unique())
    
    trades_df = trades_df[trades_df["feature_symbol"].isin(feature_symbols)]
    if trades_df.empty:
        return pd.DataFrame()
    
    # Ensure trades have entry_time as index
    trades_df = trades_df.set_index("entry_time")
    
    # Prepare features: features_df has timestamp as index, symbol as column
    feats = features_df.copy()
    if feats.index.name != "timestamp":
        if "timestamp" in feats.columns:
            feats = feats.set_index("timestamp")
        else:
            return pd.DataFrame()
    
    if "symbol" not in feats.columns:
        return pd.DataFrame()
    
    # Join using feature_symbol
    labeled = pd.merge_asof(
        trades_df.sort_index(),
        feats.sort_index(),
        left_index=True,
        right_index=True,
        left_by="feature_symbol",
        right_by="symbol",
        direction="backward",
        tolerance=pd.Timedelta("5min")
    )
    
    if labeled.empty:
        return pd.DataFrame()
    
    # Binary label
    labeled["label"] = (labeled["pnl"] > 0).astype(int)
    labeled["target_pnl"] = labeled["pnl"]
    
    return labeled


if __name__ == "__main__":
    import sys
    print("ml_features.py loaded successfully")
    print("Functions: rolling_stats, rolling_trend, regime_flags, time_features,")
    print("           expiry_features, cross_asset_features, portfolio_heat,")
    print("           load_parquet_data, load_signal_panel, extract_labels_from_states,")
    print("           normalize_symbol_for_features, build_features, make_labels")
