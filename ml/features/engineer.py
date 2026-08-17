"""Feature engineering for crypto price data."""
import pandas as pd
import numpy as np
from typing import List, Dict


def add_returns(df: pd.DataFrame, windows: List[int]) -> pd.DataFrame:
    """Add log returns over multiple windows."""
    out = df.copy()
    for w in windows:
        out[f"ret_{w}"] = np.log(out["close"] / out["close"].shift(w))
    return out


def add_volatility(df: pd.DataFrame, windows: List[int]) -> pd.DataFrame:
    """Add rolling volatility (std of log returns)."""
    out = df.copy()
    ret_1 = np.log(out["close"] / out["close"].shift(1))
    for w in windows:
        out[f"vol_{w}"] = ret_1.rolling(w).std() * np.sqrt(24 * 60 / 15 * 365)  # annualized
    return out


def add_moving_averages(df: pd.DataFrame, windows: List[int]) -> pd.DataFrame:
    """Add moving averages and distance from MA."""
    out = df.copy()
    for w in windows:
        ma = out["close"].rolling(w).mean()
        out[f"ma_{w}"] = ma
        out[f"dist_ma_{w}"] = (out["close"] - ma) / ma
    return out


def add_rsi(df: pd.DataFrame, window: int = 14) -> pd.DataFrame:
    """Add RSI."""
    out = df.copy()
    delta = out["close"].diff()
    gain = delta.where(delta > 0, 0).rolling(window).mean()
    loss = -delta.where(delta < 0, 0).rolling(window).mean()
    rs = gain / loss
    out[f"rsi_{window}"] = 100 - (100 / (1 + rs))
    return out


def add_macd(df: pd.DataFrame) -> pd.DataFrame:
    """Add MACD."""
    out = df.copy()
    ema_12 = out["close"].ewm(span=12).mean()
    ema_26 = out["close"].ewm(span=26).mean()
    out["macd"] = ema_12 - ema_26
    out["macd_signal"] = out["macd"].ewm(span=9).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]
    return out


def add_bollinger_bands(df: pd.DataFrame, window: int = 20, num_std: float = 2) -> pd.DataFrame:
    """Add Bollinger Bands."""
    out = df.copy()
    ma = out["close"].rolling(window).mean()
    std = out["close"].rolling(window).std()
    out[f"bb_upper_{window}"] = ma + num_std * std
    out[f"bb_lower_{window}"] = ma - num_std * std
    out[f"bb_width_{window}"] = (out[f"bb_upper_{window}"] - out[f"bb_lower_{window}"]) / ma
    out[f"bb_pos_{window}"] = (out["close"] - out[f"bb_lower_{window}"]) / (out[f"bb_upper_{window}"] - out[f"bb_lower_{window}"])
    return out


def add_volume_features(df: pd.DataFrame, windows: List[int]) -> pd.DataFrame:
    """Add volume-based features."""
    out = df.copy()
    for w in windows:
        out[f"vol_ma_{w}"] = out["volume"].rolling(w).mean()
        out[f"vol_ratio_{w}"] = out["volume"] / out[f"vol_ma_{w}"]
    return out


def add_microstructure(df: pd.DataFrame) -> pd.DataFrame:
    """Add microstructure features from OHLCV."""
    out = df.copy()
    
    # High-Low spread (proxy for bid-ask)
    out["hl_spread"] = (out["high"] - out["low"]) / out["close"]
    
    # Close-to-Close vs High-Low range (efficiency)
    out["cc_hl_ratio"] = (out["close"] - out["close"].shift(1)).abs() / (out["high"] - out["low"])
    
    # Upper/Lower shadow
    out["upper_shadow"] = (out["high"] - out[["open", "close"]].max(axis=1)) / out["close"]
    out["lower_shadow"] = (out[["open", "close"]].min(axis=1) - out["low"]) / out["close"]
    
    # Body size
    out["body_size"] = (out["close"] - out["open"]).abs() / out["close"]
    
    # Gap
    out["gap"] = (out["open"] - out["close"].shift(1)) / out["close"].shift(1)
    
    return out


def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add time-based cyclical features."""
    out = df.copy()
    idx = out.index
    
    # Hour of day (0-23)
    hour = idx.hour
    out["hour_sin"] = np.sin(2 * np.pi * hour / 24)
    out["hour_cos"] = np.cos(2 * np.pi * hour / 24)
    
    # Day of week (0-6)
    dow = idx.dayofweek
    out["dow_sin"] = np.sin(2 * np.pi * dow / 7)
    out["dow_cos"] = np.cos(2 * np.pi * dow / 7)
    
    # Session indicators
    out["is_asia"] = ((hour >= 0) & (hour < 8)).astype(int)
    out["is_london"] = ((hour >= 8) & (hour < 16)).astype(int)
    out["is_ny"] = ((hour >= 13) & (hour < 21)).astype(int)
    
    return out


def engineer_features(df: pd.DataFrame, config: Dict) -> pd.DataFrame:
    """Main feature engineering pipeline."""
    windows = config.get("windows", [5, 10, 20, 50])
    
    out = df.copy()
    out = add_returns(out, windows)
    out = add_volatility(out, windows)
    out = add_moving_averages(out, windows)
    out = add_rsi(out)
    out = add_macd(out)
    out = add_bollinger_bands(out)
    out = add_volume_features(out, windows)
    
    if config.get("include_microstructure", True):
        out = add_microstructure(out)
    
    out = add_time_features(out)
    
    # Forward fill then drop NaN
    out = out.ffill().dropna()
    
    return out


def get_feature_columns(df: pd.DataFrame) -> List[str]:
    """Get list of feature columns (exclude OHLCV)."""
    exclude = ["open", "high", "low", "close", "volume"]
    return [c for c in df.columns if c not in exclude]


if __name__ == "__main__":
    import yaml
    with open("configs/pipeline/phase1.yaml") as f:
        config = yaml.safe_load(f)
    
    # Test with dummy data
    dates = pd.date_range("2024-01-01", periods=1000, freq="15min", tz="UTC")
    np.random.seed(42)
    close = 50000 * np.exp(np.cumsum(np.random.randn(1000) * 0.01))
    df = pd.DataFrame({
        "open": close * (1 + np.random.randn(1000) * 0.001),
        "high": close * (1 + np.abs(np.random.randn(1000)) * 0.002),
        "low": close * (1 - np.abs(np.random.randn(1000)) * 0.002),
        "close": close,
        "volume": np.random.rand(1000) * 1000
    }, index=dates)
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    
    feat = engineer_features(df, config["features"])
    print(f"Original columns: {list(df.columns)}")
    print(f"Feature columns: {get_feature_columns(feat)}")
    print(f"Total features: {len(get_feature_columns(feat))}")
    print(f"Shape: {feat.shape}")