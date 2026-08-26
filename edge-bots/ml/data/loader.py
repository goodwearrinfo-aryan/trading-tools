"""Data loader for crypto OHLCV data using CCXT."""
import ccxt
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime, timezone, timedelta
import yaml
import pickle
import hashlib


class DataLoader:
    def __init__(self, config_path="configs/pipeline/phase1.yaml"):
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        
        self.symbols = self.config["symbols"]
        self.timeframe = self.config["timeframe"]
        self.lookback_days = self.config["lookback_days"]
        
        exchange_name = self.config["data"].get("exchange", "binance")
        market_type = self.config["data"].get("market_type", "future")
        
        if market_type == "future":
            self.exchange = getattr(ccxt, exchange_name)({
                "options": {"defaultType": "future"},
                "enableRateLimit": True
            })
        else:
            self.exchange = getattr(ccxt, exchange_name)({"enableRateLimit": True})
        
        self.cache_dir = Path(self.config["data"].get("cache_dir", "./data_cache"))
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_key(self, symbol, start, end):
        key = f"{symbol}_{self.timeframe}_{start}_{end}"
        return hashlib.md5(key.encode()).hexdigest()

    def _get_cache_path(self, symbol, start, end):
        key = self._cache_key(symbol, start, end)
        return self.cache_dir / f"{key}.pkl"

    def fetch_ohlcv(self, symbol, start=None, end=None):
        """Fetch OHLCV data for a symbol."""
        if start is None:
            start = datetime.now(timezone.utc) - timedelta(days=self.lookback_days)
        if end is None:
            end = datetime.now(timezone.utc)
        
        cache_path = self._get_cache_path(symbol, start.isoformat(), end.isoformat())
        
        if cache_path.exists():
            with open(cache_path, "rb") as f:
                return pickle.load(f)
        
        since = int(start.timestamp() * 1000)
        limit = 1000
        all_ohlcv = []
        
        while True:
            ohlcv = self.exchange.fetch_ohlcv(symbol, self.timeframe, since=since, limit=limit)
            if not ohlcv:
                break
            all_ohlcv.extend(ohlcv)
            since = ohlcv[-1][0] + 1
            if ohlcv[-1][0] >= int(end.timestamp() * 1000):
                break
        
        df = pd.DataFrame(all_ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df = df.set_index("timestamp")
        df = df[~df.index.duplicated(keep="first")]
        df = df.sort_index()
        df = df[(df.index >= start) & (df.index <= end)]
        
        with open(cache_path, "wb") as f:
            pickle.dump(df, f)
        
        return df

    def fetch_all_symbols(self):
        """Fetch data for all configured symbols."""
        data = {}
        for symbol in self.symbols:
            print(f"Fetching {symbol}...")
            df = self.fetch_ohlcv(symbol)
            data[symbol] = df
            print(f"  {len(df)} bars")
        return data


if __name__ == "__main__":
    loader = DataLoader()
    data = loader.fetch_all_symbols()
    for sym, df in data.items():
        print(f"{sym}: {len(df)} rows, {df.index[0]} to {df.index[-1]}")