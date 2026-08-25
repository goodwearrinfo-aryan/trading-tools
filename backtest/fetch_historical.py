#!/usr/bin/env python3
"""
fetch_historical.py — Step 1: Historical Data Fetcher
Async, rate-limited, checkpoint-resumable fetcher for OHLCV, funding rates, and delivery futures.
All keyless via CCXT public endpoints.
"""

import asyncio
import json
import time
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, asdict
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict

import ccxt
import pandas as pd
import numpy as np

from config import (
    BASE, DATA_DIR, ALL_SYMBOLS, CORE_SYMBOLS, TIMEFRAMES, LOOKBACK_DAYS,
    VENUE_CONFIG, VENUE_PRIORITY, DERIBIT_30M_SYMBOLS, STABLECOIN_PAIRS,
    MARKET_TYPES, CHECKPOINT_FILE, MAX_CONCURRENT_REQUESTS, REQUEST_TIMEOUT,
    MAX_RETRIES, RETRY_BACKOFF_BASE, LOG_LEVEL, LOG_FILE, LOOKBACK_DAYS,
    MIN_BARS, FUNDING_RECONSTRUCT, FUNDING_VALIDATE_CORR, FUNDING_PERIODS_PER_DAY,
)

# Import DataLoader locally to avoid circular import
import sys
sys.path.insert(0, str(BASE / "backtest"))
from backtest_channels import DataLoader

# Setup logging
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ============================================================================
# CHECKPOINT & STATE
# ============================================================================
@dataclass
class FetchCheckpoint:
    venue: str
    market_type: str
    symbol: str
    timeframe: str
    last_fetched_ts: int  # milliseconds since epoch
    bars_fetched: int
    updated_at: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "FetchCheckpoint":
        return cls(**d)


class CheckpointManager:
    def __init__(self, path: Path):
        self.path = path
        self.checkpoints: Dict[str, FetchCheckpoint] = {}
        self._load()

    def _load(self):
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text())
                for key, cp_data in data.items():
                    self.checkpoints[key] = FetchCheckpoint.from_dict(cp_data)
                logger.info(f"Loaded {len(self.checkpoints)} checkpoints")
            except Exception as e:
                logger.warning(f"Failed to load checkpoint: {e}")

    def save(self):
        data = {k: v.to_dict() for k, v in self.checkpoints.items()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(self.path)

    def get_key(self, venue: str, market_type: str, symbol: str, timeframe: str) -> str:
        return f"{venue}:{market_type}:{symbol}:{timeframe}"

    def get(self, venue: str, market_type: str, symbol: str, timeframe: str) -> Optional[FetchCheckpoint]:
        key = self.get_key(venue, market_type, symbol, timeframe)
        return self.checkpoints.get(key)

    def update(self, venue: str, market_type: str, symbol: str, timeframe: str,
               last_fetched_ts: int, bars_fetched: int):
        key = self.get_key(venue, market_type, symbol, timeframe)
        self.checkpoints[key] = FetchCheckpoint(
            venue=venue,
            market_type=market_type,
            symbol=symbol,
            timeframe=timeframe,
            last_fetched_ts=last_fetched_ts,
            bars_fetched=bars_fetched,
            updated_at=datetime.now(timezone.utc).isoformat()
        )
        self.save()


# ============================================================================
# RATE LIMITER
# ============================================================================
class RateLimiter:
    def __init__(self, limits: Dict[str, int], max_concurrent: int = MAX_CONCURRENT_REQUESTS):
        self.semaphores = {venue: asyncio.Semaphore(limit) for venue, limit in limits.items()}
        self.global_sem = asyncio.Semaphore(max_concurrent)
        self.last_request = {venue: 0.0 for venue in limits}
        self.min_interval = {venue: 60.0 / limit for venue, limit in limits.items()}

    async def acquire(self, venue: str):
        await self.global_sem.acquire()
        await self.semaphores[venue].acquire()
        
        # Per-venue rate limit
        now = time.time()
        elapsed = now - self.last_request.get(venue, 0)
        min_int = self.min_interval.get(venue, 0.1)
        if elapsed < min_int:
            await asyncio.sleep(min_int - elapsed)
        
        self.last_request[venue] = time.time()

    def release(self, venue: str):
        self.semaphores[venue].release()
        self.global_sem.release()


# ============================================================================
# EXCHANGE FACTORY
# ============================================================================
def create_exchange(venue: str, market_type: str = "spot") -> ccxt.Exchange:
    """Create CCXT exchange instance with appropriate options."""
    options = {"enableRateLimit": True}
    
    if market_type == "perp":
        options["options"] = {"defaultType": "future"}
    elif market_type == "delivery":
        options["options"] = {"defaultType": "delivery"}
    
    exchange_class = getattr(ccxt, venue)
    return exchange_class(options)


# ============================================================================
# FETCHER
# ============================================================================
class HistoricalFetcher:
    def __init__(self):
        self.checkpoint_mgr = CheckpointManager(CHECKPOINT_FILE)
        self.rate_limiter = RateLimiter({v: c["rate_limit"] for v, c in VENUE_CONFIG.items()})
        self.executor = ThreadPoolExecutor(max_workers=4)
        self.stats = {"fetched": 0, "errors": 0, "skipped": 0}

    async def fetch_ohlcv_batch(self, exchange: ccxt.Exchange, symbol: str,
                                 timeframe: str, since: int, limit: int = 1000) -> List[List]:
        """Fetch OHLCV batch with retries."""
        for attempt in range(MAX_RETRIES):
            try:
                loop = asyncio.get_event_loop()
                ohlcv = await loop.run_in_executor(
                    self.executor,
                    lambda: exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
                )
                return ohlcv
            except ccxt.RateLimitExceeded:
                wait = RETRY_BACKOFF_BASE ** (attempt + 1)
                logger.warning(f"Rate limit on {exchange.id} {symbol}, waiting {wait}s")
                await asyncio.sleep(wait)
            except ccxt.NetworkError as e:
                wait = RETRY_BACKOFF_BASE ** (attempt + 1)
                logger.warning(f"Network error {exchange.id} {symbol}: {e}, waiting {wait}s")
                await asyncio.sleep(wait)
            except ccxt.ExchangeError as e:
                # Skip this symbol/timeframe for this exchange if not supported
                logger.warning(f"Exchange error {exchange.id} {symbol} {timeframe}: {e}")
                return []
            except Exception as e:
                logger.error(f"Fetch error {exchange.id} {symbol} {timeframe}: {e}")
                if attempt == MAX_RETRIES - 1:
                    raise
                await asyncio.sleep(RETRY_BACKOFF_BASE ** (attempt + 1))
        return []

    async def fetch_funding_history(self, exchange: ccxt.Exchange, symbol: str,
                                     since: int, limit: int = 1000) -> List[Dict]:
        """Fetch funding rate history."""
        if not hasattr(exchange, "fetchFundingRateHistory"):
            return []
        for attempt in range(MAX_RETRIES):
            try:
                loop = asyncio.get_event_loop()
                rates = await loop.run_in_executor(
                    self.executor,
                    lambda: exchange.fetch_funding_rate_history(symbol, since=since, limit=limit)
                )
                return rates
            except Exception as e:
                if attempt == MAX_RETRIES - 1:
                    logger.warning(f"Funding history failed {exchange.id} {symbol}: {e}")
                    return []
                await asyncio.sleep(RETRY_BACKOFF_BASE ** (attempt + 1))
        return []

    def get_save_path(self, market_type: str, symbol: str, timeframe: str, date_str: str) -> Path:
        """Get parquet save path with partitioning."""
        path = DATA_DIR / market_type / symbol / timeframe / f"date={date_str}" / "data.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def ohlcv_to_df(self, ohlcv: List[List], symbol: str, timeframe: str) -> pd.DataFrame:
        """Convert OHLCV list to DataFrame."""
        if not ohlcv:
            return pd.DataFrame()
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df["symbol"] = symbol
        df["timeframe"] = timeframe
        return df

    def funding_to_df(self, rates: List[Dict], symbol: str) -> pd.DataFrame:
        """Convert funding rates to DataFrame."""
        if not rates:
            return pd.DataFrame()
        df = pd.DataFrame(rates)
        # Normalize columns
        if "timestamp" in df.columns:
            df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        elif "datetime" in df.columns:
            df["timestamp"] = pd.to_datetime(df["datetime"], utc=True)
        df["symbol"] = symbol
        return df

    def save_partitioned(self, df: pd.DataFrame, market_type: str, symbol: str, timeframe: str):
        """Save DataFrame partitioned by date."""
        if df.empty:
            return
        df["date"] = df["timestamp"].dt.date.astype(str)
        for date_str, group in df.groupby("date"):
            path = self.get_save_path(market_type, symbol, timeframe, date_str)
            # Append or overwrite
            if path.exists():
                existing = pd.read_parquet(path)
                combined = pd.concat([existing, group]).drop_duplicates(subset=["timestamp"]).sort_values("timestamp")
                combined.to_parquet(path, index=False)
            else:
                group.to_parquet(path, index=False)

    async def fetch_symbol_timeframe(self, venue: str, market_type: str, symbol: str,
                                      timeframe: str, start_ts: int, end_ts: int) -> int:
        """Fetch all data for a symbol/timeframe between start and end timestamps."""
        key = f"{venue}:{market_type}:{symbol}:{timeframe}"
        checkpoint = self.checkpoint_mgr.get(venue, market_type, symbol, timeframe)
        
        if checkpoint:
            fetch_since = checkpoint.last_fetched_ts + 1
            logger.info(f"Resuming {key} from {datetime.fromtimestamp(fetch_since/1000, tz=timezone.utc)}")
        else:
            fetch_since = start_ts
        
        if fetch_since >= end_ts:
            logger.info(f"{key} already up to date")
            self.stats["skipped"] += 1
            return 0

        exchange = create_exchange(venue, market_type)
        # load_markets is sync in newer CCXT
        exchange.load_markets()
        
        # Format symbol for CCXT
        ccxt_symbol = f"{symbol}/USDT"
        if market_type == "perp":
            ccxt_symbol = f"{symbol}/USDT:USDT"
        elif market_type == "delivery":
            # Find matching quarterly delivery future
            markets = exchange.markets
            delivery_symbols = [m for m in markets if markets[m].get("future") and markets[m].get("delivery") 
                              and markets[m].get("base") == symbol and "USDT" in m]
            if not delivery_symbols:
                logger.warning(f"No delivery future for {venue} {symbol}")
                return 0
            ccxt_symbol = delivery_symbols[0]  # Use first (nearest) quarterly
        
        total_fetched = 0
        current_since = fetch_since
        
        while current_since < end_ts:
            await self.rate_limiter.acquire(venue)
            try:
                ohlcv = await self.fetch_ohlcv_batch(exchange, ccxt_symbol, timeframe, current_since, 1000)
                self.rate_limiter.release(venue)
                
                if not ohlcv:
                    logger.info(f"No more data for {key} at {datetime.fromtimestamp(current_since/1000, tz=timezone.utc)}")
                    break
                
                df = self.ohlcv_to_df(ohlcv, symbol, timeframe)
                if df.empty:
                    break
                
                # Filter to our range
                df = df[(df["timestamp"] >= pd.Timestamp(current_since, unit="ms", tz="UTC")) & 
                        (df["timestamp"] < pd.Timestamp(end_ts, unit="ms", tz="UTC"))]
                
                if df.empty:
                    break
                
                self.save_partitioned(df, market_type, symbol, timeframe)
                
                bars = len(df)
                total_fetched += bars
                current_since = int(df["timestamp"].iloc[-1].timestamp() * 1000) + 1
                
                # Update checkpoint
                self.checkpoint_mgr.update(venue, market_type, symbol, timeframe, current_since - 1, total_fetched)
                
                logger.info(f"{key} fetched {bars} bars (total: {total_fetched}) up to {df['timestamp'].iloc[-1]}")
                
                # Rate limit courtesy
                await asyncio.sleep(0.1)
                
            except Exception as e:
                self.rate_limiter.release(venue)
                logger.error(f"Error fetching {key}: {e}")
                self.stats["errors"] += 1
                await asyncio.sleep(5)
                continue
        
        self.stats["fetched"] += total_fetched
        return total_fetched

    async def fetch_funding_rates(self, venue: str, symbol: str, start_ts: int, end_ts: int) -> int:
        """Fetch funding rate history for perp symbols."""
        exchange = create_exchange(venue, "perp")
        exchange.load_markets()
        
        ccxt_symbol = f"{symbol}/USDT:USDT"
        
        # Get checkpoint
        key = f"{venue}:funding:{symbol}:1h"  # funding stored at 1h resolution
        checkpoint = self.checkpoint_mgr.get(venue, "funding", symbol, "1h")
        
        if checkpoint:
            fetch_since = checkpoint.last_fetched_ts + 1
        else:
            fetch_since = start_ts
        
        if fetch_since >= end_ts:
            return 0
        
        total_fetched = 0
        current_since = fetch_since
        
        while current_since < end_ts:
            await self.rate_limiter.acquire(venue)
            try:
                rates = await self.fetch_funding_history(exchange, ccxt_symbol, current_since, 1000)
                self.rate_limiter.release(venue)
                
                if not rates:
                    break
                
                df = self.funding_to_df(rates, symbol)
                if df.empty:
                    break
                
                df = df[(df["timestamp"] >= pd.Timestamp(current_since, unit="ms", tz="UTC")) & 
                        (df["timestamp"] < pd.Timestamp(end_ts, unit="ms", tz="UTC"))]
                
                if df.empty:
                    break
                
                # Save as funding market type
                self.save_partitioned(df, "funding", symbol, "1h")
                
                bars = len(df)
                total_fetched += bars
                if "timestamp" in df.columns:
                    current_since = int(df["timestamp"].iloc[-1].timestamp() * 1000) + 1
                
                self.checkpoint_mgr.update(venue, "funding", symbol, "1h", current_since - 1, total_fetched)
                logger.info(f"{venue}:funding:{symbol} fetched {bars} rates")
                
                await asyncio.sleep(0.1)
                
            except Exception as e:
                self.rate_limiter.release(venue)
                logger.error(f"Error fetching funding {venue} {symbol}: {e}")
                self.stats["errors"] += 1
                await asyncio.sleep(5)
        
        return total_fetched

    async def run(self):
        """Main fetch orchestration with venue failure tracking."""
        logger.info(f"Starting historical fetch for {LOOKBACK_DAYS} days")
        
        end_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
        start_ts = int((datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).timestamp() * 1000)
        
        # Get active venues
        venues = list(VENUE_CONFIG.keys())
        
        # Track venue failures to skip consistently failing venues
        venue_failures = defaultdict(int)
        MAX_VENUE_FAILURES = 5
        
        async def safe_fetch(coro, venue: str, context: str):
            """Execute coroutine with venue failure tracking."""
            try:
                return await coro
            except Exception as e:
                venue_failures[venue] += 1
                logger.warning(f"{venue} failure ({venue_failures[venue]}/{MAX_VENUE_FAILURES}) for {context}: {e}")
                if venue_failures[venue] >= MAX_VENUE_FAILURES:
                    logger.error(f"Venue {venue} exceeded max failures, skipping for remaining operations")
                raise
        
        # Fetch spot OHLCV (USDT pairs)
        for venue in venues:
            if venue_failures.get(venue, 0) >= MAX_VENUE_FAILURES:
                logger.warning(f"Skipping {venue} (too many failures)")
                continue
            if not VENUE_CONFIG[venue]["spot"]:
                continue
            for symbol in ALL_SYMBOLS:
                for timeframe in TIMEFRAMES["core"]:
                    if venue_failures.get(venue, 0) >= MAX_VENUE_FAILURES:
                        break
                    if venue == "deribit" and timeframe == "30m" and symbol not in DERIBIT_30M_SYMBOLS:
                        continue
                    try:
                        await safe_fetch(self.fetch_symbol_timeframe(venue, "spot", symbol, timeframe, start_ts, end_ts), 
                                       venue, f"spot:{symbol}:{timeframe}")
                    except Exception:
                        pass  # already logged
        
        # Fetch BTC-denominated pairs for triangular arbitrage (binance only)
        btc_pairs = [s for s in CORE_SYMBOLS if s != "BTC"]
        for symbol in btc_pairs:
            for timeframe in TIMEFRAMES["core"]:
                if timeframe == "30m" and symbol not in DERIBIT_30M_SYMBOLS:
                    continue
                try:
                    await safe_fetch(self.fetch_symbol_timeframe("binance", "spot", f"{symbol}/BTC", timeframe, start_ts, end_ts),
                                   "binance", f"spot:{symbol}/BTC")
                except Exception:
                    pass
        
        # Fetch perp OHLCV
        for venue in venues:
            if venue_failures.get(venue, 0) >= MAX_VENUE_FAILURES:
                continue
            if not VENUE_CONFIG[venue]["perp"]:
                continue
            for symbol in CORE_SYMBOLS:
                for timeframe in TIMEFRAMES["core"]:
                    if venue_failures.get(venue, 0) >= MAX_VENUE_FAILURES:
                        break
                    if venue == "deribit" and timeframe == "30m" and symbol not in DERIBIT_30M_SYMBOLS:
                        continue
                    try:
                        await safe_fetch(self.fetch_symbol_timeframe(venue, "perp", symbol, timeframe, start_ts, end_ts),
                                       venue, f"perp:{symbol}:{timeframe}")
                    except Exception:
                        pass
        
        # Fetch delivery futures (binance only)
        if VENUE_CONFIG["binance"]["delivery"]:
            for symbol in CORE_SYMBOLS:
                for timeframe in ["1h", "4h", "1d"]:
                    try:
                        await safe_fetch(self.fetch_symbol_timeframe("binance", "delivery", symbol, timeframe, start_ts, end_ts),
                                       "binance", f"delivery:{symbol}:{timeframe}")
                    except Exception:
                        pass
        
        # Fetch funding rates with reconstruction fallback
        if FUNDING_RECONSTRUCT:
            for venue in venues:
                if venue_failures.get(venue, 0) >= MAX_VENUE_FAILURES:
                    continue
                if not VENUE_CONFIG[venue]["perp"]:
                    continue
                for symbol in CORE_SYMBOLS:
                    try:
                        await safe_fetch(self.fetch_funding_rates(venue, symbol, start_ts, end_ts),
                                       venue, f"funding:{symbol}")
                    except Exception:
                        pass
        
        # Fetch stablecoin pairs (spot only, binance)
        for pair in STABLECOIN_PAIRS:
            symbol = pair.split("/")[0]
            for timeframe in ["30m", "1h", "4h"]:
                try:
                    await safe_fetch(self.fetch_symbol_timeframe("binance", "spot", symbol, timeframe, start_ts, end_ts),
                                   "binance", f"spot:{symbol}:{timeframe}")
                except Exception:
                    pass
        
        # If funding rates missing or incomplete, reconstruct from perp/spot basis
        if FUNDING_RECONSTRUCT:
            await self.reconstruct_funding_rates(start_ts, end_ts)
        
        logger.info(f"Fetch complete. Stats: {self.stats}")
        return self.stats
    
    async def reconstruct_funding_rates(self, start_ts: int, end_ts: int):
        """Reconstruct funding rates from perp/spot basis for full history."""
        logger.info("Reconstructing funding rates from perp/spot basis...")
        
        venues = list(VENUE_CONFIG.keys())
        
        for symbol in CORE_SYMBOLS:
            for venue in venues:
                if not VENUE_CONFIG[venue]["perp"] or not VENUE_CONFIG[venue]["spot"]:
                    continue
                
                # Load perp and spot data
                perp_df = self.data.load("perp", symbol, "1h")
                spot_df = self.data.load("spot", symbol, "1h")
                
                if perp_df.empty or spot_df.empty:
                    continue
                
                # Align on timestamp
                merged = pd.merge_asof(perp_df.sort_values("timestamp"), 
                                       spot_df.sort_values("timestamp"),
                                       on="timestamp", direction="nearest", 
                                       suffixes=("_perp", "_spot"))
                
                if merged.empty:
                    continue
                
                # Compute implied funding from basis
                merged["basis"] = (merged["close_perp"] - merged["close_spot"]) / merged["close_spot"]
                # 8h funding ≈ basis / 3 (3 funding periods per day)
                merged["implied_funding_rate"] = merged["basis"] / 3
                
                # Save reconstructed funding rates
                funding_df = merged[["timestamp", "implied_funding_rate"]].copy()
                funding_df.columns = ["timestamp", "fundingRate"]
                funding_df["symbol"] = symbol
                funding_df["timeframe"] = "1h"
                
                # Save partitioned
                funding_df["date"] = funding_df["timestamp"].dt.date.astype(str)
                for date_str, group in funding_df.groupby("date"):
                    path = self.get_save_path("funding", symbol, "1h", date_str)
                    if path.exists():
                        existing = pd.read_parquet(path)
                        combined = pd.concat([existing, group]).drop_duplicates(subset=["timestamp"]).sort_values("timestamp")
                        combined.to_parquet(path, index=False)
                    else:
                        group.to_parquet(path, index=False)
                
                logger.info(f"Reconstructed funding for {venue}:{symbol} 1h")


async def main():
    fetcher = HistoricalFetcher()
    await fetcher.run()


if __name__ == "__main__":
    asyncio.run(main())