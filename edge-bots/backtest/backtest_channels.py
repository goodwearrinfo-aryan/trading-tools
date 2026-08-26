#!/usr/bin/env python3
"""
backtest_channels.py — Step 2: Channel Backtest Engine
Exact replication of profit_monitor signal logic with paper execution simulation.
"""

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field
from collections import defaultdict
import numpy as np
import pandas as pd

from config import (
    BASE, DATA_DIR, RESULTS_DIR, ALL_SYMBOLS, CORE_SYMBOLS, STABLECOIN_PAIRS,
    TIMEFRAMES, VENUE_CONFIG, VENUE_PRIORITY, BASE_SLIPPAGE_BPS, CHANNEL_SLIPPAGE_MULT,
    PERSIST_MIN, MAX_NOTIONAL, MIN_DEPTH, MIN_NET, MAX_HOLD_DAYS,
    PAPER_EQUITY, KELLY_FRACTION, FUNDING_RECONSTRUCT, FUNDING_PERIODS_PER_DAY,
    LOOKBACK_DAYS,
)

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ============================================================================
# DATA LOADER
# ============================================================================
class DataLoader:
    """Loads parquet data on demand with caching."""
    
    def __init__(self):
        self.cache: Dict[str, pd.DataFrame] = {}
    
    def _get_key(self, market_type: str, symbol: str, timeframe: str) -> str:
        return f"{market_type}:{symbol}:{timeframe}"
    
    def _resolve_symbol(self, market_type: str, symbol: str) -> str:
        """Resolve symbol to base symbol for data lookup."""
        # Convert pair format (ETH/USDT) to base symbol (ETH)
        if "/" in symbol:
            return symbol.split("/")[0]
        return symbol
    
    def load(self, market_type: str, symbol: str, timeframe: str) -> pd.DataFrame:
        base_symbol = self._resolve_symbol(market_type, symbol)
        key = self._get_key(market_type, base_symbol, timeframe)
        if key in self.cache:
            return self.cache[key]
        
        path = DATA_DIR / market_type / base_symbol / timeframe
        if not path.exists():
            return pd.DataFrame()
        
        # Load all date partitions
        frames = []
        for date_dir in sorted(path.glob("date=*")):
            file = date_dir / "data.parquet"
            if file.exists():
                df = pd.read_parquet(file)
                frames.append(df)
        
        if not frames:
            return pd.DataFrame()
        
        df = pd.concat(frames, ignore_index=True).sort_values("timestamp").reset_index(drop=True)
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        self.cache[key] = df
        return df
    
    def get_aligned_bars(self, market_type: str, symbol: str, timeframe: str, 
                         start_ts: int, end_ts: int) -> pd.DataFrame:
        """Get bars aligned to exact timeframe grid."""
        df = self.load(market_type, symbol, timeframe)
        if df.empty:
            return df
        
        start = pd.Timestamp(start_ts, unit="ms", tz="UTC")
        end = pd.Timestamp(end_ts, unit="ms", tz="UTC")
        mask = (df["timestamp"] >= start) & (df["timestamp"] < end)
        return df[mask].reset_index(drop=True)


# ============================================================================
# SLIPPAGE MODEL
# ============================================================================
def estimate_slippage_bps(channel: str, venue: str) -> float:
    base = BASE_SLIPPAGE_BPS.get(venue, 10.0)
    mult = CHANNEL_SLIPPAGE_MULT.get(channel, 1.0)
    return base * mult


def apply_slippage(price: float, side: str, slippage_bps: float) -> float:
    """Apply slippage to price. Buy pays more (higher), sell receives less (lower)."""
    slippage = price * slippage_bps / 10000
    if side == "buy":
        return price + slippage
    else:
        return price - slippage


# ============================================================================
# POSITION TRACKING
# ============================================================================
@dataclass
class Position:
    symbol: str
    venue: str
    channel: str
    side: str  # "long" or "short"
    qty: float
    entry_price: float
    entry_time: pd.Timestamp
    entry_bar_idx: int
    notional: float
    fees_paid: float = 0.0
    funding_paid: float = 0.0
    unrealized_pnl: float = 0.0


@dataclass
class Trade:
    symbol: str
    venue: str
    channel: str
    side: str  # "buy" or "sell"
    qty: float
    price: float
    notional: float
    fees: float
    timestamp: pd.Timestamp
    bar_idx: int
    is_entry: bool
    position_id: Optional[str] = None


# ============================================================================
# CHANNEL BACKTEST BASE
# ============================================================================
class ChannelBacktester:
    def __init__(self, data_loader: DataLoader, channel_name: str, params: Dict):
        self.data = data_loader
        self.channel = channel_name
        self.params = params
        
        # Extract params
        self.notional = params.get("notional", 1000.0)
        self.min_depth = params.get("min_depth", 5000.0)
        self.min_net = params.get("min_net", 0.001)
        self.max_hold_days = params.get("max_hold_days", 3.0)
        self.persist_min = params.get("persist_min", 3)
        self.max_notional = params.get("max_notional", 50000.0)
        
        # State
        self.positions: Dict[str, Position] = {}
        self.trades: List[Trade] = []
        self.persist_counters: Dict[str, int] = defaultdict(int)
        self.equity_curve: List[Dict] = []
        self.current_equity = PAPER_EQUITY
        
        # Kelly sizing
        self.kelly_fraction = KELLY_FRACTION
    
    def _get_position_key(self, venue: str, symbol: str) -> str:
        return f"{venue}:{symbol}"
    
    def _calculate_kelly_size(self, win_rate: float, avg_win: float, avg_loss: float) -> float:
        """Calculate Kelly-optimal position size as fraction of equity."""
        if avg_loss <= 0 or win_rate <= 0:
            return 0.0
        b = avg_win / avg_loss
        p = win_rate
        q = 1 - p
        kelly = (p * b - q) / b
        kelly = max(0, min(kelly * self.kelly_fraction, 0.25))
        return kelly * self.current_equity
    
    def _check_depth(self, df: pd.DataFrame, idx: int) -> bool:
        """Check if depth requirement met (placeholder - would need order book data)."""
        # For now, assume depth is sufficient
        # In reality, would check order book snapshots
        return True
    
    def _execute_trade(self, venue: str, symbol: str, side: str, qty: float, 
                       price: float, channel: str, bar_idx: int, timestamp: pd.Timestamp,
                       is_entry: bool = True) -> Trade:
        """Execute a trade with slippage and fees."""
        slippage_bps = estimate_slippage_bps(channel, venue)
        fill_price = apply_slippage(price, side, slippage_bps)
        
        notional = qty * fill_price
        fee_bps = BASE_SLIPPAGE_BPS.get(venue, 10.0)  # use fee as slippage proxy
        fee = notional * fee_bps / 10000
        
        trade = Trade(
            symbol=symbol,
            venue=venue,
            channel=channel,
            side=side,
            qty=qty,
            price=fill_price,
            notional=notional,
            fees=fee,
            timestamp=timestamp,
            bar_idx=bar_idx,
            is_entry=is_entry
        )
        self.trades.append(trade)
        return trade
    
    def _update_position(self, venue: str, symbol: str, side: str, qty: float,
                         price: float, channel: str, timestamp: pd.Timestamp, bar_idx: int):
        """Update or create position."""
        key = self._get_position_key(venue, symbol)
        
        if key not in self.positions:
            # New position
            pos = Position(
                symbol=symbol,
                venue=venue,
                channel=channel,
                side="long" if side == "buy" else "short",
                qty=qty,
                entry_price=price,
                entry_time=timestamp,
                entry_bar_idx=bar_idx,
                notional=qty * price
            )
            self.positions[key] = pos
        else:
            # Update existing
            pos = self.positions[key]
            if (pos.side == "long" and side == "buy") or (pos.side == "short" and side == "sell"):
                # Adding to position
                new_qty = pos.qty + qty
                pos.entry_price = (pos.entry_price * pos.qty + price * qty) / new_qty
                pos.qty = new_qty
                pos.notional = pos.qty * pos.entry_price
            else:
                # Reducing/closing position
                close_qty = min(qty, pos.qty)
                pnl = close_qty * (price - pos.entry_price) if pos.side == "long" else \
                      close_qty * (pos.entry_price - price)
                pos.qty -= close_qty
                pos.notional = pos.qty * pos.entry_price
                if pos.qty <= 0:
                    del self.positions[key]
    
    def _check_persist(self, signal_key: str, signal_active: bool) -> bool:
        """Check persistence gate."""
        if signal_active:
            self.persist_counters[signal_key] += 1
        else:
            self.persist_counters[signal_key] = 0
        return self.persist_counters[signal_key] >= self.persist_min
    
    def _record_equity(self, timestamp: pd.Timestamp, bar_idx: int):
        """Record equity curve snapshot."""
        unrealized = sum(p.unrealized_pnl for p in self.positions.values())
        total_equity = self.current_equity + unrealized
        drawdown = (total_equity - self.current_equity) / self.current_equity if self.current_equity > 0 else 0
        self.equity_curve.append({
            "timestamp": timestamp,
            "bar_idx": bar_idx,
            "equity": total_equity,
            "unrealized_pnl": unrealized,
            "realized_pnl": self.current_equity - PAPER_EQUITY,
            "drawdown": drawdown,
            "open_positions": len(self.positions)
        })
    
    def _update_unrealized_pnl(self, timestamp: pd.Timestamp, bar_idx: int, current_prices: Dict[str, float]):
        """Update unrealized PnL for all open positions based on current prices."""
        for pos in self.positions.values():
            # Map position symbol to price key (e.g., "ETH" -> "ETH/USDT")
            price_key = f"{pos.symbol}/USDT"
            price = current_prices.get(price_key)
            if price is None:
                continue
            if pos.side == "long":
                pos.unrealized_pnl = pos.qty * (price - pos.entry_price)
            else:
                pos.unrealized_pnl = pos.qty * (pos.entry_price - price)
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """Main backtest loop - to be implemented by subclasses."""
        raise NotImplementedError


# ============================================================================
# CHANNEL IMPLEMENTATIONS
# ============================================================================

class TriangularBacktester(ChannelBacktester):
    """Triangular arbitrage: X/USDT · X/BTC · BTC/USDT on Binance spot."""
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        logger.info(f"Running {self.channel} backtest...")
        
        # Load required data
        for symbol in CORE_SYMBOLS:
            if symbol == "BTC":
                continue
            self.data.load("spot", symbol, "30m")
            self.data.load("spot", f"{symbol}/BTC", "30m")
        self.data.load("spot", "BTC/USDT", "30m")
        
        # Get BTC/USDT as reference
        btc_df = self.data.get_aligned_bars("spot", "BTC/USDT", "30m", start_ts, end_ts)
        if btc_df.empty:
            return pd.DataFrame(), pd.DataFrame()
        
        for bar_idx in range(len(btc_df)):
            timestamp = btc_df.iloc[bar_idx]["timestamp"]
            btc_price = btc_df.iloc[bar_idx]["close"]
            
            for symbol in CORE_SYMBOLS:
                if symbol == "BTC":
                    continue
                
                # Load data for this symbol
                eth_usdt = self.data.get_aligned_bars("spot", f"{symbol}/USDT", "30m", start_ts, end_ts)
                eth_btc = self.data.get_aligned_bars("spot", f"{symbol}/BTC", "30m", start_ts, end_ts)
                
                if eth_usdt.empty or eth_btc.empty or bar_idx >= len(eth_usdt) or bar_idx >= len(eth_btc):
                    continue
                
                # Get prices
                eth_usdt_price = eth_usdt.iloc[bar_idx]["close"]
                eth_btc_price = eth_btc.iloc[bar_idx]["close"]
                
                # Approximate bid/ask from close
                eth_usdt_bid = eth_usdt_price * 0.9995
                eth_usdt_ask = eth_usdt_price * 1.0005
                eth_btc_bid = eth_btc_price * 0.9995
                eth_btc_ask = eth_btc_price * 1.0005
                btc_usdt_bid = btc_price * 0.9995
                btc_usdt_ask = btc_price * 1.0005
                
                # Forward: USDT -> ETH -> BTC -> USDT
                fee = (1 - BASE_SLIPPAGE_BPS["binance"] / 10000) ** 3
                fwd = (1 / eth_usdt_ask) * eth_btc_bid * btc_usdt_bid * fee - 1
                rev = (1 / btc_usdt_ask) * (1 / eth_btc_ask) * eth_usdt_bid * fee - 1
                edge = max(fwd, rev)
                
                signal_key = f"triangular:{symbol}"
                signal_active = edge > self.min_net
                persisted = self._check_persist(signal_key, signal_active)
                
                pos_key = f"triangular:{symbol}"
                has_position = pos_key in self.positions
                
                if persisted and signal_active and not has_position:
                    # Execute new triangular arb
                    direction = "forward" if fwd > rev else "reverse"
                    qty = self.notional / eth_usdt.iloc[bar_idx]["close"]
                    
                    if direction == "forward":
                        # Buy ETH/USDT, Sell ETH/BTC, Sell BTC/USDT
                        self._execute_trade("binance", f"{symbol}/USDT", "buy", qty, 
                                          eth_usdt_ask, self.channel, bar_idx, timestamp)
                        self._execute_trade("binance", f"{symbol}/BTC", "sell", qty,
                                          eth_btc_bid, self.channel, bar_idx, timestamp)
                        self._execute_trade("binance", "BTC/USDT", "sell", qty,
                                          btc_usdt_bid, self.channel, bar_idx, timestamp)
                    else:
                        # Reverse
                        qty = self.notional / btc_price
                        self._execute_trade("binance", "BTC/USDT", "buy", qty,
                                          btc_usdt_ask, self.channel, bar_idx, timestamp)
                        self._execute_trade("binance", f"{symbol}/BTC", "buy", qty,
                                          eth_btc_ask, self.channel, bar_idx, timestamp)
                        self._execute_trade("binance", f"{symbol}/USDT", "sell", qty,
                                          eth_usdt_bid, self.channel, bar_idx, timestamp)
                    
                    # Mark position
                    pos = Position(
                        symbol=symbol,
                        venue="binance",
                        channel=self.channel,
                        side="long" if direction == "forward" else "short",
                        qty=qty,
                        entry_price=eth_usdt.iloc[bar_idx]["close"],
                        entry_time=timestamp,
                        entry_bar_idx=bar_idx,
                        notional=self.notional
                    )
                    self.positions[pos_key] = pos
                
                elif has_position:
                    pos = self.positions[pos_key]
                    # Check max holding period
                    bars_held = bar_idx - pos.entry_bar_idx
                    max_hold_bars = int(self.max_hold_days * 48)  # 30m bars per day
                    force_close = bars_held >= max_hold_bars
                    
                    # Also close if signal reverses or edge drops significantly
                    signal_close = not signal_active or edge <= self.min_net * 0.5
                    
                    if force_close or (not signal_active or edge <= self.min_net * 0.5):
                        # Close position if signal reverses, edge drops significantly, or max hold reached
                        pos = self.positions[pos_key]
                        direction = "forward" if pos.side == "long" else "reverse"
                        qty = pos.qty
                        
                        if pos.side == "long":
                            # Close forward: Sell ETH/USDT, Buy ETH/BTC, Buy BTC/USDT
                            self._execute_trade("binance", f"{symbol}/USDT", "sell", qty, 
                                              eth_usdt_bid, self.channel, bar_idx, timestamp, is_entry=False)
                            self._execute_trade("binance", f"{symbol}/BTC", "buy", qty,
                                              eth_btc_ask, self.channel, bar_idx, timestamp, is_entry=False)
                            self._execute_trade("binance", "BTC/USDT", "buy", qty,
                                              btc_usdt_ask, self.channel, bar_idx, timestamp, is_entry=False)
                        else:
                            # Reverse close
                            self._execute_trade("binance", "BTC/USDT", "sell", qty,
                                              btc_usdt_bid, self.channel, bar_idx, timestamp, is_entry=False)
                            self._execute_trade("binance", f"{symbol}/BTC", "sell", qty,
                                              eth_btc_bid, self.channel, bar_idx, timestamp, is_entry=False)
                            self._execute_trade("binance", f"{symbol}/USDT", "buy", qty,
                                              eth_usdt_ask, self.channel, bar_idx, timestamp, is_entry=False)
                        
                        del self.positions[pos_key]
            
            # Update unrealized PnL for all open positions
            current_prices = {}
            for symbol in CORE_SYMBOLS:
                if symbol == "BTC":
                    continue
                eth_usdt = self.data.get_aligned_bars("spot", f"{symbol}/USDT", "30m", start_ts, end_ts)
                if not eth_usdt.empty and bar_idx < len(eth_usdt):
                    current_prices[f"{symbol}/USDT"] = eth_usdt.iloc[bar_idx]["close"]
                eth_btc = self.data.get_aligned_bars("spot", f"{symbol}/BTC", "30m", start_ts, end_ts)
                if not eth_btc.empty and bar_idx < len(eth_btc):
                    current_prices[f"{symbol}/BTC"] = eth_btc.iloc[bar_idx]["close"]
            current_prices["BTC/USDT"] = btc_price
            
            self._update_unrealized_pnl(timestamp, bar_idx, current_prices)
            self._record_equity(timestamp, bar_idx)
        
        trades_df = pd.DataFrame([t.__dict__ for t in self.trades])
        equity_df = pd.DataFrame(self.equity_curve)
        return trades_df, equity_df


class DepegBacktester(ChannelBacktester):
    """Stablecoin depeg mean-revert on Binance spot."""
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        logger.info(f"Running {self.channel} backtest...")
        
        for pair in STABLECOIN_PAIRS:
            df = self.data.get_aligned_bars("spot", pair, "30m", start_ts, end_ts)
            if df.empty:
                continue
            
            for bar_idx, row in df.iterrows():
                timestamp = row["timestamp"]
                price = row["close"]
                
                # Depeg signal: price deviates from 1.0
                deviation = abs(price - 1.0)
                edge_bps = deviation * 10000  # convert to bps
                
                signal_key = f"depeg:{pair}"
                signal_active = edge_bps > self.min_net * 10000
                persisted = self._check_persist(signal_key, signal_active)
                
                pos_key = f"binance:{pair}"
                has_position = pos_key in self.positions
                
                if persisted and signal_active and not has_position:
                    qty = self.notional / price
                    if price < 1.0:
                        # Buy below peg
                        self._execute_trade("binance", pair, "buy", qty, price,
                                          self.channel, bar_idx, timestamp)
                        self._update_position("binance", pair, "buy", qty, price, 
                                            self.channel, timestamp, bar_idx)
                    else:
                        # Sell above peg
                        self._execute_trade("binance", pair, "sell", qty, price,
                                          self.channel, bar_idx, timestamp)
                        self._update_position("binance", pair, "sell", qty, price,
                                            self.channel, timestamp, bar_idx)
                
                # Check for position close - need to get pos here for close logic
                pos = self.positions.get(pos_key)
                has_position = pos is not None
                
                if has_position and (not signal_active or edge_bps <= self.min_net * 10000 * 0.5 or 
                       (timestamp - pos.entry_time).total_seconds() / 3600 / 24 >= self.max_hold_days):
                    # Close position if signal reverses, edge drops significantly, or max hold time exceeded
                    pos = self.positions[pos_key]
                    qty = pos.qty
                    hold_hours = (timestamp - pos.entry_time).total_seconds() / 3600
                    hold_days = (timestamp - pos.entry_time).total_seconds() / 3600 / 24
                    print(f'  CLOSE CHECK: pair={pair}, side={pos.side}, hold_hours={hold_hours:.1f}, hold_days={hold_days:.3f}, max_hold={self.max_hold_days}, signal_active={signal_active}, edge_bps={edge_bps:.1f}, threshold={self.min_net * 10000 * 0.5:.1f}, close_signal={not signal_active or edge_bps <= self.min_net * 10000 * 0.5}, hold_days={hold_days:.3f}')
                    if pos.side == "long":
                        # Close long: sell
                        self._execute_trade("binance", pair, "sell", qty, price,
                                          self.channel, bar_idx, timestamp, is_entry=False)
                    else:
                        # Close short: buy
                        self._execute_trade("binance", pair, "buy", qty, price,
                                          self.channel, bar_idx, timestamp, is_entry=False)
                    del self.positions[pos_key]
            
            self._record_equity(timestamp, bar_idx)
        
        trades_df = pd.DataFrame([t.__dict__ for t in self.trades])
        equity_df = pd.DataFrame(self.equity_curve)
        return trades_df, equity_df


class XSpotBacktester(ChannelBacktester):
    """Cross-venue spot arbitrage."""
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        logger.info(f"Running {self.channel} backtest...")
        
        venues = ["binance", "bybit", "okx"]
        
        for symbol in CORE_SYMBOLS:
            # Load data for all venues
            dfs = {}
            for v in venues:
                df = self.data.get_aligned_bars("spot", f"{symbol}/USDT", "30m", start_ts, end_ts)
                if not df.empty:
                    dfs[v] = df
            
            if len(dfs) < 2:
                continue
            
            # Use binance as reference timeline
            ref_df = dfs.get("binance")
            if ref_df is None:
                continue
            
            for bar_idx, row in ref_df.iterrows():
                timestamp = row["timestamp"]
                
                # Get prices from all venues at this bar
                prices = {}
                for v, df in dfs.items():
                    if bar_idx < len(df):
                        prices[v] = df.iloc[bar_idx]["close"]
                
                if len(prices) < 2:
                    continue
                
                # Find cross-venue arb
                min_price = min(prices.values())
                max_price = max(prices.values())
                buy_venue = min(prices, key=prices.get)
                sell_venue = max(prices, key=prices.get)
                
                edge = (max_price - min_price) / min_price
                edge_bps = edge * 10000
                
                signal_key = f"xspot:{symbol}:{buy_venue}:{sell_venue}"
                signal_active = edge_bps > self.min_net * 10000
                persisted = self._check_persist(signal_key, signal_active)
                
                if persisted and signal_active:
                    qty = self.notional / min_price
                    # Buy on cheap venue
                    self._execute_trade(buy_venue, f"{symbol}/USDT", "buy", qty,
                                      min_price, self.channel, bar_idx, timestamp)
                    # Sell on expensive venue
                    self._execute_trade(sell_venue, f"{symbol}/USDT", "sell", qty,
                                      max_price, self.channel, bar_idx, timestamp)
                
                self._record_equity(timestamp, bar_idx)
        
        trades_df = pd.DataFrame([t.__dict__ for t in self.trades])
        equity_df = pd.DataFrame(self.equity_curve)
        return trades_df, equity_df


class DatedBasisBacktester(ChannelBacktester):
    """Dated futures cash & carry (long spot + short quarterly future)."""
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        logger.info(f"Running {self.channel} backtest...")
        
        for symbol in CORE_SYMBOLS:
            # Load spot
            spot_df = self.data.get_aligned_bars("spot", f"{symbol}/USDT", "1h", start_ts, end_ts)
            if spot_df.empty:
                continue
            
            # Load delivery futures (binance)
            delivery_df = self.data.load("delivery", symbol, "1h")
            if delivery_df.empty:
                continue
            
            # Filter delivery to quarterly contracts
            delivery_df = delivery_df[delivery_df["symbol"].str.contains(r"\d{6}", regex=True)]
            if delivery_df.empty:
                continue
            
            for bar_idx, row in spot_df.iterrows():
                if bar_idx >= len(spot_df) - 1:
                    break
                timestamp = row["timestamp"]
                spot_price = row["close"]
                
                # Find matching delivery future (simplified: use first available)
                delivery_price = delivery_df.iloc[min(bar_idx, len(delivery_df)-1)]["close"]
                
                # Calculate basis
                days_to_expiry = 90  # placeholder
                basis = (delivery_price - spot_price) / spot_price
                annualized = basis * 365 / days_to_expiry
                edge_bps = annualized * 10000
                
                # Net after fees (3 legs: spot buy, future sell, roll)
                fee_cost = 3 * BASE_SLIPPAGE_BPS["binance"] / 10000
                net_edge = annualized - fee_cost * 365 / days_to_expiry
                
                signal_key = f"dated_basis:{symbol}"
                signal_active = net_edge > 0.05  # 5% min APY
                persisted = self._check_persist(signal_key, signal_active)
                
                if persisted and signal_active:
                    qty = self.notional / spot_price
                    # Long spot
                    self._execute_trade("binance", f"{symbol}/USDT", "buy", qty,
                                      spot_price, self.channel, bar_idx, timestamp)
                    # Short delivery future
                    self._execute_trade("binance", delivery_df.iloc[min(bar_idx, len(delivery_df)-1)]["symbol"], 
                                      "sell", qty, delivery_price, self.channel, bar_idx, timestamp)
                
                self._record_equity(timestamp, bar_idx)
        
        trades_df = pd.DataFrame([t.__dict__ for t in self.trades])
        equity_df = pd.DataFrame(self.equity_curve)
        return trades_df, equity_df


class FundingArbBacktester(ChannelBacktester):
    """Funding rate arbitrage: short high funding / long low funding."""
    
    def run(self, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        logger.info(f"Running {self.channel} backtest...")
        
        venues = ["binance", "bybit", "okx", "deribit"]
        
        for symbol in CORE_SYMBOLS:
            # Load perp data for all venues
            perp_dfs = {}
            for v in venues:
                df = self.data.get_aligned_bars("perp", f"{symbol}/USDT:USDT", "1h", start_ts, end_ts)
                if not df.empty:
                    perp_dfs[v] = df
            
            if len(perp_dfs) < 2:
                continue
            
            # Load funding rates
            funding_dfs = {}
            for v in venues:
                df = self.data.load("funding", symbol, "1h")
                if not df.empty:
                    funding_dfs[v] = df
            
            # Use first venue as reference
            ref_venue = list(perp_dfs.keys())[0]
            ref_df = perp_dfs[ref_venue]
            
            for bar_idx, row in ref_df.iterrows():
                timestamp = row["timestamp"]
                
                # Get funding rates at this bar
                rates = {}
                for v, df in funding_dfs.items():
                    if bar_idx < len(df):
                        rates[v] = df.iloc[bar_idx].get("fundingRate", 0)
                
                if len(rates) < 2:
                    continue
                
                # Find max spread
                max_rate = max(rates.values())
                min_rate = min(rates.values())
                high_venue = max(rates, key=rates.get)
                low_venue = min(rates, key=rates.get)
                
                spread = max_rate - min_rate
                annualized = spread * FUNDING_PERIODS_PER_DAY * 365
                edge_bps = annualized * 10000
                
                # Breakeven days
                fee_cost = (BASE_SLIPPAGE_BPS[high_venue] + BASE_SLIPPAGE_BPS[low_venue]) / 10000 * 2
                be_days = fee_cost / spread if spread > 0 else 999
                
                signal_key = f"funding_arb:{symbol}:{high_venue}:{low_venue}"
                signal_active = (annualized > 0.10) and (be_days < 3.0)  # >10% APY, <3d breakeven
                persisted = self._check_persist(signal_key, signal_active)
                
                if persisted and signal_active:
                    qty = self.notional / perp_dfs[high_venue].iloc[bar_idx]["close"]
                    # Short high funding
                    self._execute_trade(high_venue, f"{symbol}/USDT:USDT", "sell", qty,
                                      perp_dfs[high_venue].iloc[bar_idx]["close"], 
                                      self.channel, bar_idx, timestamp)
                    # Long low funding
                    self._execute_trade(low_venue, f"{symbol}/USDT:USDT", "buy", qty,
                                      perp_dfs[low_venue].iloc[bar_idx]["close"], 
                                      self.channel, bar_idx, timestamp)
                
                self._record_equity(timestamp, bar_idx)
        
        trades_df = pd.DataFrame([t.__dict__ for t in self.trades])
        equity_df = pd.DataFrame(self.equity_curve)
        return trades_df, equity_df


# Placeholder classes for remaining channels
class XFundLiveBacktester(ChannelBacktester):
    def run(self, start_ts: int, end_ts: int):
        logger.info(f"Running {self.channel} backtest (placeholder)...")
        return pd.DataFrame(), pd.DataFrame()


class BasisDatedLiveBacktester(ChannelBacktester):
    def run(self, start_ts: int, end_ts: int):
        logger.info(f"Running {self.channel} backtest (placeholder)...")
        return pd.DataFrame(), pd.DataFrame()


class GraduatedBacktester(ChannelBacktester):
    def run(self, start_ts: int, end_ts: int):
        logger.info(f"Running {self.channel} backtest (placeholder)...")
        return pd.DataFrame(), pd.DataFrame()


# ============================================================================
# BACKTEST ORCHESTRATOR
# ============================================================================
CHANNEL_CLASSES = {
    "triangular": TriangularBacktester,
    "depeg": DepegBacktester,
    "xspot": XSpotBacktester,
    "dated_basis": DatedBasisBacktester,
    "funding_arb": FundingArbBacktester,
    "xfund_live": XFundLiveBacktester,
    "basis_dated_live": BasisDatedLiveBacktester,
    "graduated": GraduatedBacktester,
}

CHANNEL_PARAMS = {
    "triangular": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 3.0, "persist_min": 1, "max_notional": 10000
    },
    "depeg": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 3.0, "persist_min": 2, "max_notional": 10000
    },
    "xspot": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 3.0, "persist_min": 2, "max_notional": 20000
    },
    "dated_basis": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 90.0, "persist_min": 4, "max_notional": 50000
    },
    "funding_arb": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 3.0, "persist_min": 3, "max_notional": 50000
    },
    "xfund_live": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 7.0, "persist_min": 4, "max_notional": 30000
    },
    "basis_dated_live": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 30.0, "persist_min": 5, "max_notional": 20000
    },
    "graduated": {
        "notional": 1000, "min_depth": 5000, "min_net": 0.001,
        "max_hold_days": 3.0, "persist_min": 999, "max_notional": 100000
    },
}


def run_backtest(channel: str, start_ts: int, end_ts: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Run a single channel backtest."""
    loader = DataLoader()
    params = CHANNEL_PARAMS.get(channel, {})
    backtester = CHANNEL_CLASSES[channel](loader, channel, params)
    return backtester.run(start_ts, end_ts)


def save_results(channel: str, trades_df: pd.DataFrame, equity_df: pd.DataFrame):
    """Save backtest results."""
    trades_path = RESULTS_DIR / "trades" / f"{channel}.csv"
    equity_path = RESULTS_DIR / "equity" / f"{channel}.csv"
    trades_path.parent.mkdir(parents=True, exist_ok=True)
    equity_path.parent.mkdir(parents=True, exist_ok=True)
    
    if not trades_df.empty:
        trades_df.to_csv(trades_path, index=False)
    if not equity_df.empty:
        equity_df.to_csv(equity_path, index=False)
    
    logger.info(f"Saved {channel}: {len(trades_df)} trades, {len(equity_df)} equity points")


def main():
    import time
    
    end_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ts = int((datetime.now(timezone.utc) - timedelta(days=365)).timestamp() * 1000)
    
    logger.info(f"Starting backtest for all channels ({LOOKBACK_DAYS} days)")
    
    for channel in CHANNEL_CLASSES:
        logger.info(f"\n=== Backtesting {channel} ===")
        try:
            trades_df, equity_df = run_backtest(channel, start_ts, end_ts)
            save_results(channel, trades_df, equity_df)
        except Exception as e:
            logger.error(f"Backtest failed for {channel}: {e}")
            import traceback
            traceback.print_exc()
    
    logger.info("All backtests complete!")


if __name__ == "__main__":
    main()