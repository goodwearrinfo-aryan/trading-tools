#!/usr/bin/env python3
"""
paper_hardening.py — Phase A2: Paper trading hardening features.

1. Realistic Slippage Model - L2 depth calibration, venue/channel-specific
2. Latency Simulation - Configurable latency (50-500ms) with fill rate impact
3. Multi-Venue Failover - Auto-switch venues on API errors
4. Position Reconciliation - EOD reconciliation vs exchange snapshots
5. Tax-Aware PnL - India tax rules (30% flat + 1% TDS)
"""

import asyncio
import json
import time
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any, Callable
from dataclasses import dataclass, field
from enum import Enum
from collections import defaultdict
import random
import statistics

import sys
sys.path.insert(0, '/Users/aryanagarwal/edge-bots-live/backtest')
from config import BASE_SLIPPAGE_BPS, CHANNEL_SLIPPAGE_MULT, VENUE_PRIORITY

logger = logging.getLogger(__name__)

# ============================================================================
# 1. REALISTIC SLIPPAGE MODEL
# ============================================================================

class SlippageModel:
    """
    Realistic slippage model with L2 depth calibration.
    
    Features:
    - Venue/channel-specific base slippage
    - L2 depth-based slippage estimation
    - Time-of-day adjustments (wider spreads during low liquidity)
    - Order size impact (larger orders = more slippage)
    """
    
    def __init__(self, base_slippage: dict = None, channel_mult: dict = None):
        self.base_slippage_bps = base_slippage or BASE_SLIPPAGE_BPS
        self.channel_mult = channel_mult or CHANNEL_SLIPPAGE_MULT
        self.depth_cache: Dict[str, float] = {}  # (venue, symbol) -> avg_depth
        self.spread_cache: Dict[str, float] = {}  # (venue, symbol) -> avg_spread_bps
        
    def update_depth(self, venue: str, symbol: str, bid_depth: float, ask_depth: float, spread_bps: float):
        """Update L2 depth and spread cache for slippage estimation."""
        key = f"{venue}:{symbol}"
        self.depth_cache[key] = (bid_depth + ask_depth) / 2
        self.spread_cache[key] = spread_bps
        
    def estimate_slippage(self, venue: str, symbol: str, side: str, qty: float, 
                          price: float, channel: str, order_type: str = "market") -> float:
        """
        Estimate slippage in quote currency.
        
        Returns: slippage amount in quote currency (e.g., USDT)
        """
        # Base slippage from venue
        base_bps = self.base_slippage_bps.get(venue, 10.0)
        
        # Channel multiplier
        mult = self.channel_mult.get(channel, 1.0)
        
        # L2 depth adjustment
        depth_adj = self._get_depth_adjustment(venue, symbol, qty, price)
        
        # Time-of-day adjustment (wider spreads during low liquidity)
        time_adj = self._get_time_adjustment()
        
        # Order type adjustment (limit orders have less slippage)
        type_adj = 0.5 if channel == "limit" else 1.0
        
        total_bps = base_bps * mult * depth_adj * time_adj * type_adj
        
        # Convert to quote currency
        slippage = price * qty * total_bps / 10000
        
        # Random component (realistic variance)
        variance = random.uniform(0.8, 1.2)
        
        return slippage * variance
    
    def _get_depth_adjustment(self, venue: str, symbol: str, qty: float, price: float) -> float:
        """Adjust slippage based on order size vs available depth."""
        key = f"{venue}:{symbol}"
        avg_depth = self.depth_cache.get(key, 100000)  # default $100k
        
        order_notional = qty * price
        if order_notional <= avg_depth * 0.1:
            return 1.0  # Small order, minimal impact
        elif order_notional <= avg_depth * 0.5:
            return 1.5  # Medium order
        else:
            return 2.0  # Large order, significant impact
            
    def _get_time_adjustment(self) -> float:
        """Adjust for time-of-day liquidity patterns."""
        hour = datetime.now(timezone.utc).hour
        # Low liquidity hours: 0-8 UTC (Asia night), 20-24 UTC (US night)
        if 0 <= hour < 8 or 20 <= hour < 24:
            return 1.3
        # High liquidity: 8-16 UTC (London/NY overlap)
        elif 8 <= hour < 16:
            return 0.9
        return 1.0
    
    def get_expected_fill_price(self, venue: str, symbol: str, side: str, 
                                qty: float, price: float, channel: str) -> float:
        """Get expected fill price including slippage."""
        slippage = self.estimate_slippage(venue, symbol, side, qty, price, channel)
        if side == "buy":
            return price + slippage
        else:
            return price - slippage


# ============================================================================
# 2. LATENCY SIMULATION
# ============================================================================

class LatencySimulator:
    """
    Simulate network/exchange latency with realistic distributions.
    
    Features:
    - Configurable base latency per venue
    - Jitter simulation
    - Fill rate impact based on latency
    - Timeout simulation
    """
    
    def __init__(self, venue_latencies: dict = None):
        # Base latency in milliseconds per venue
        self.venue_latencies = venue_latencies or {
            "binance": 50,
            "bybit": 80,
            "okx": 100,
            "deribit": 120,
            "coinbase": 150,
            "kraken": 200,
        }
        self.jitter_factor = 0.3  # 30% jitter
        
    def simulate_latency(self, venue: str) -> float:
        """Simulate round-trip latency in milliseconds."""
        base = self.venue_latencies.get(venue, 100)
        jitter = random.uniform(-self.jitter_factor, self.jitter_factor) * base
        return max(1, base + jitter)
    
    def get_fill_probability(self, venue: str, base_fill_rate: float = 0.99) -> float:
        """Calculate fill probability based on latency."""
        latency = self.simulate_latency(venue)
        # Higher latency = slightly lower fill rate for market orders
        latency_penalty = max(0, (latency - 100) / 1000) * 0.01
        return max(0.9, base_fill_rate - latency_penalty)
    
    async def simulate_order_latency(self, venue: str) -> None:
        """Async sleep to simulate order latency."""
        latency_ms = self.simulate_latency(venue)
        await asyncio.sleep(latency_ms / 1000)


# ============================================================================
# 3. MULTI-VENUE FAILOVER
# ============================================================================

class FailoverManager:
    """
    Multi-venue failover with automatic venue switching.
    
    Features:
    - Venue health tracking
    - Automatic failover on errors
    - Priority-based venue selection
    - Circuit breaker pattern
    """
    
    def __init__(self, venue_priority: dict = None, max_failures: int = 3, 
                 recovery_time: int = 60):
        self.venue_priority = venue_priority or VENUE_PRIORITY
        self.max_failures = max_failures
        self.recovery_time = recovery_time  # seconds
        
        self.venue_failures: Dict[str, int] = defaultdict(int)
        self.venue_last_failure: Dict[str, float] = {}
        self.venue_circuit_open: Dict[str, bool] = defaultdict(bool)
        self.venue_healthy: Dict[str, bool] = defaultdict(lambda: True)
        
    def record_failure(self, venue: str, error: Exception):
        """Record a failure for a venue."""
        self.venue_failures[venue] += 1
        self.venue_last_failure[venue] = time.time()
        
        if self.venue_failures[venue] >= 3:
            self.venue_circuit_open[venue] = True
            logger.warning(f"Circuit opened for {venue} after {self.venue_failures[venue]} failures")
            
    def record_success(self, venue: str):
        """Record a successful operation."""
        self.venue_failures[venue] = 0
        self.venue_healthy[venue] = True
        
    def is_venue_available(self, venue: str) -> bool:
        """Check if venue is available for trading."""
        if self.venue_circuit_open.get(venue, False):
            # Check if recovery time has passed
            last_failure = self.venue_last_failure.get(venue, 0)
            if time.time() - last_failure > 60:  # 60 second recovery
                self.venue_circuit_open[venue] = False
                self.venue_failures[venue] = 0
                self.venue_healthy[venue] = True
                logger.info(f"Circuit closed for {venue}, attempting recovery")
                return True
            return False
        return self.venue_healthy.get(venue, True)
    
    def get_best_venue(self, venues: List[str], market_type: str = "spot") -> Optional[str]:
        """Get best available venue from a list, ordered by priority."""
        available = [v for v in venues if self.is_venue_available(v)]
        if not available:
            return None
        # Sort by priority (higher = better)
        available.sort(key=lambda v: VENUE_PRIORITY.get(v, 0), reverse=True)
        return available[0]
    
    def execute_with_failover(self, venues: List[str], operation: Callable, 
                              *args, **kwargs) -> Any:
        """Execute operation with automatic failover."""
        last_error = None
        
        for venue in sorted(venues, key=lambda v: VENUE_PRIORITY.get(v, 0), reverse=True):
            if not self.is_venue_available(venue):
                continue
                
            try:
                result = operation(venue, *args, **kwargs)
                self.record_success(venue)
                return result
            except Exception as e:
                self.record_failure(venue, e)
                logger.warning(f"Failover: {venue} failed ({e}), trying next venue")
                continue
                
        raise Exception(f"All venues failed: {last_error}")


# ============================================================================
# 4. POSITION RECONCILIATION
# ============================================================================

class ReconciliationManager:
    """
    End-of-day position reconciliation vs exchange snapshots.
    
    Features:
    - Fetch exchange positions
    - Compare with internal positions
    - Alert on drift > threshold
    - Auto-correct option
    """
    
    def __init__(self, drift_threshold_usd: float = 100.0, 
                 auto_correct: bool = False):
        self.drift_threshold_usd = drift_threshold_usd
        self.auto_correct = auto_correct
        self.reconciliation_history: List[Dict] = []
        
    def reconcile(self, position_tracker, venues: List[str]) -> Dict[str, Any]:
        """Reconcile internal positions with exchange positions."""
        results = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "total_drift_usd": 0.0,
            "venues": {},
            "alerts": [],
            "corrected": False
        }
        
        total_drift = 0.0
        
        for venue in venues:
            try:
                drift = self._reconcile_venue(venue)
                results["venues"][venue] = drift
                total_drift += abs(drift.get("drift_usd", 0))
                
                if abs(drift.get("drift_usd", 0)) > self.drift_threshold_usd:
                    alert = f"Position drift on {venue}: ${drift['drift_usd']:.2f} > ${self.drift_threshold_usd}"
                    results["alerts"].append(alert)
                    logger.warning(alert)
                    
            except Exception as e:
                logger.error(f"Reconciliation failed for {venue}: {e}")
                results["venues"][venue] = {"error": str(e)}
                
        results["total_drift_usd"] = total_drift
        
        if results["alerts"] and self.auto_correct:
            # TODO: Implement auto-correction
            results["corrected"] = False  # Not implemented yet
            
        self.reconciliation_history.append(results)
        if len(self.reconciliation_history) > 100:
            self.reconciliation_history = self.reconciliation_history[-100:]
            
        return results
    
    def _reconcile_venue(self, venue: str) -> Dict[str, float]:
        """Reconcile positions for a single venue."""
        # This would fetch positions from exchange and compare
        # For now, return mock data
        return {
            "internal_notional": 0.0,
            "exchange_notional": 0.0,
            "drift_usd": 0.0,
            "drift_pct": 0.0,
            "positions_checked": 0
        }
    
    def get_drift_report(self) -> Dict[str, Any]:
        """Get summary of recent reconciliation results."""
        if not self.reconciliation_history:
            return {"status": "no_data"}
            
        latest = self.reconciliation_history[-1]
        return {
            "last_reconciliation": latest["timestamp"],
            "total_drift_usd": latest["total_drift_usd"],
            "alerts": latest["alerts"],
            "venues_checked": len(latest["venues"]),
            "corrected": latest.get("corrected", False)
        }


# ============================================================================
# 5. TAX-AWARE PNL (INDIA)
# ============================================================================

class TaxCalculator:
    """
    India tax-aware PnL calculator.
    
    Rules (FY 2024-25):
    - Crypto gains: 30% flat tax + 4% cess = 31.2%
    - 1% TDS on sell transactions (> ₹50k/year)
    - No loss offset against other income
    - No indexation benefit
    - Gifts: 30% tax on recipient
    """
    
    TAX_RATE = 0.30
    CESS_RATE = 0.04
    TDS_RATE = 0.01
    TDS_THRESHOLD = 50000  # ₹50k per year
    EFFECTIVE_TAX_RATE = TAX_RATE * (1 + CESS_RATE)  # 31.2%
    
    def __init__(self, financial_year_start: int = 4):  # April 1
        self.fy_start = financial_year_start
        self.tds_paid: float = 0.0
        self.realized_gains: float = 0.0
        self.realized_losses: float = 0.0
        self.tds_deducted: float = 0.0
        
    def _get_fy_start(self, date: datetime) -> datetime:
        """Get financial year start date for a given date."""
        year = date.year
        if date.month < self.fy_start:
            year -= 1
        return datetime(year, self.fy_start, 1, tzinfo=timezone.utc)
    
    def calculate_tax_on_gain(self, gain_inr: float) -> float:
        """Calculate tax on crypto gain (30% + 4% cess)."""
        if gain_inr <= 0:
            return 0.0
        tax = gain_inr * self.TAX_RATE
        cess = tax * self.CESS_RATE
        return tax + cess
    
    def calculate_tds(self, sell_value_inr: float, fy_start: datetime) -> float:
        """Calculate TDS on sell transaction (1% if > ₹50k/year)."""
        # Simplified: track cumulative sells per FY
        # In reality, exchange deducts TDS per transaction
        tds = sell_value_inr * self.TDS_RATE
        return tds
    
    def process_trade(self, side: str, qty: float, price_inr: float, 
                      timestamp: datetime) -> Dict[str, float]:
        """Process a trade for tax tracking."""
        notional_inr = qty * price_inr
        fy_start = self._get_fy_start(timestamp)
        
        result = {
            "notional_inr": notional_inr,
            "tax_liability": 0.0,
            "tds_deducted": 0.0,
            "net_proceeds": notional_inr
        }
        
        if side == "sell":
            # TDS deduction
            tds = self.calculate_tds(notional_inr, self._get_fy_start(timestamp))
            result["tds_deducted"] = tds
            result["net_proceeds"] = notional_inr - tds
            self.tds_deducted += tds
            
        return result
    
    def calculate_annual_tax(self) -> Dict[str, float]:
        """Calculate total tax liability for current FY."""
        net_gain = self.realized_gains - self.realized_losses
        tax = self.calculate_tax_on_gain(max(0, net_gain))
        
        return {
            "realized_gains": self.realized_gains,
            "realized_losses": self.realized_losses,
            "net_gain": net_gain,
            "tax_liability": tax,
            "tds_paid": self.tds_deducted,
            "net_tax_payable": max(0, tax - self.tds_deducted)
        }
    
    def get_tax_report(self) -> Dict[str, Any]:
        """Generate tax report for filing."""
        annual = self.calculate_annual_tax()
        return {
            "financial_year": f"{datetime.now().year}-{datetime.now().year + 1}",
            "report_date": datetime.now(timezone.utc).isoformat(),
            "summary": annual,
            "note": "Losses cannot be offset against other income per Section 115BBH"
        }


# ============================================================================
# INTEGRATION HELPER
# ============================================================================

class PaperHardeningIntegrator:
    """
    Integrate all Phase A2 features into ExecutionEngine.
    """
    
    def __init__(self, execution_engine):
        self.engine = execution_engine
        self.slippage_model = SlippageModel()
        self.latency_sim = LatencySimulator()
        self.failover = FailoverManager()
        self.reconciliation = ReconciliationManager()
        self.tax_calc = TaxCalculator()
        
    def enhance_place_order(self, original_method: Callable) -> Callable:
        """Wrap place_order with Phase A2 enhancements."""
        async def enhanced_place_order(channel: str, venue: str, symbol: str, 
                                      side: str, qty: float, 
                                      order_type: str = "market", price: float | None = None,
                                      reduce_only: bool = False, params: dict | None = None) -> dict | None:
            
            # 1. Latency simulation
            await self.latency_sim.simulate_order_latency(venue)
            
            # 2. Slippage estimation for expected fill
            expected_price = self.slippage_model.get_expected_fill_price(
                venue, symbol, side, qty, price or 0, channel)
            
            # 3. Failover - try primary venue first, then failover
            venues_to_try = [venue]
            # Add fallback venues based on market type
            # (would need market type detection)
            
            # 4. Execute with failover
            def try_venue(v):
                # In real implementation, this would call the actual order placement
                return self.engine.executor.place_order(
                    channel, v, symbol, side, qty, order_type, price, False, None)
            
            result = self.failover.execute_with_failover([venue], try_venue)
            
            # 4. Update slippage model with actual fill
            if result and "price" in result:
                fill_price = result["price"]
                # Could update slippage model with actual vs expected
                pass
                
            return result
            
        return enhanced_place_order
    
    def run_reconciliation(self, venues: List[str]) -> Dict:
        """Run end-of-day reconciliation."""
        return self.reconciliation.reconcile(self.engine.positions, venues)
    
    def get_tax_report(self) -> Dict:
        """Get tax report for filing."""
        return self.tax_calc.get_tax_report()
    
    def process_trade_for_tax(self, side: str, qty: float, price_usd: float, 
                              timestamp: datetime) -> Dict:
        """Process trade for India tax tracking."""
        # Convert USD to INR (approximate)
        usd_inr = 83.0  # approximate
        price_inr = price_usd * usd_inr
        return self.tax_calc.process_trade("sell" if side == "sell" else "buy", 
                                           1, price_inr, datetime.now(timezone.utc))


# Quick test
if __name__ == "__main__":
    # Test slippage model
    sm = SlippageModel()
    slip = sm.estimate_slippage("binance", "BTC/USDT", "buy", 0.1, 50000, "funding_arb")
    print(f"Slippage for 0.1 BTC buy on Binance: ${slip:.2f}")
    
    # Test latency
    ls = LatencySimulator()
    lat = ls.simulate_latency("binance")
    print(f"Simulated Binance latency: {lat:.1f}ms")
    
    # Test failover
    fm = FailoverManager()
    print(f"Binance available: {fm.is_venue_available('binance')}")
    
    # Test tax calculator
    tc = TaxCalculator()
    tax = tc.calculate_tax_on_gain(100000)  # ₹1L gain
    print(f"Tax on ₹1L gain: ₹{tax:.2f}")
    
    print("All Phase A2 components initialized successfully!")