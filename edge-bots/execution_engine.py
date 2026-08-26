#!/usr/bin/env python3
"""execution_engine — paper execution layer for profit_monitor signals.

Places orders via CCXT with idempotency keys, tracks positions/PnL,
enforces risk controls. Paper-only by default.
"""

import sys, json, time, uuid, hashlib
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import ccxt

import edgelib as E
from profit_monitor import STATE, PERSIST_MIN, VENUES, NOTIONAL, MIN_DEPTH, MIN_ANN, MIN_BASIS_ANN, MIN_NET, MAX_HOLD_D, PERSIST_MIN_TF, UNIV, TRI_X, STABLES, VENUES, get_exch, perp, spot, book_depth, run_with_timeout
import edgelib as E

sys.path.insert(0, '/Users/aryanagarwal/edge-bots-live/backtest')
from config import VENUE_PRIORITY

# Phase A3: ML Enhancements
try:
    from ml_regime import MLEnhancer
    ML_ENHANCER_AVAILABLE = True
except ImportError as e:
    ML_ENHANCER_AVAILABLE = False
    _ML_ENHANCER_ERROR = str(e)

# Phase A4: Persistence
try:
    from execution.persistence import create_persistence_manager, SyncPersistenceManager
    PERSISTENCE_AVAILABLE = True
except ImportError as e:
    PERSISTENCE_AVAILABLE = False
    _PERSISTENCE_ERROR = str(e)

EXEC_STATE = E.BASE / "execution_state.json"
IDEMPOTENCY_DIR = E.BASE / "idempotency_keys"
IDEMPOTENCY_DIR.mkdir(exist_ok=True)


def _idempotency_key(channel: str, symbol: str, side: str, params_hash: str) -> str:
    """Generate deterministic idempotency key for an order."""
    raw = f"{channel}|{symbol}|{side}|{params_hash}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _save_idempotency(key: str, order_id: str, metadata: dict):
    """Persist idempotency key with order metadata."""
    path = IDEMPOTENCY_DIR / f"{key}.json"
    path.write_text(json.dumps({"order_id": order_id, "metadata": metadata, "ts": datetime.now(timezone.utc).isoformat()}))


def _load_idempotency(key: str) -> str | None:
    """Check if idempotency key exists, return order_id if found."""
    path = IDEMPOTENCY_DIR / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text()).get("order_id")
    return None


# ============================================================================
# POSTGRESQL-BACKED POSITION TRACKER
# ============================================================================

class PositionTracker:
    """Track positions and PnL across venues with mark-to-market, backed by PostgreSQL."""
    
    def __init__(self, persistence_manager=None):
        self.persistence = persistence_manager
        self._cache: Dict[str, Dict] = {}
        self._loaded = False
    
    async def _ensure_loaded(self):
        """Load positions from database on first access."""
        if self._loaded or not PERSISTENCE_AVAILABLE or not self.persistence:
            return
        try:
            positions = await self.persistence.load_positions()
            self._cache = {k: v for k, v in positions.items()}
            self._loaded = True
        except Exception as e:
            logger.warning(f"Failed to load positions from DB: {e}")
            self._loaded = True
    
    def _get_cache_key(self, venue: str, symbol: str) -> str:
        return f"{venue}|{symbol}"
    
    def _get_position(self, venue: str, symbol: str) -> Dict:
        """Get position from cache, loading from DB if needed."""
        key = self._get_cache_key(venue, symbol)
        if key not in self._cache:
            self._cache[key] = {
                "qty": 0.0, "avg_price": 0.0, "side": "flat", "venue": "", 
                "orders": [], "channel": "unknown", "realized_pnl": 0.0, "unrealized_pnl": 0.0
            }
        return self._cache[key]
    
    async def update(self, venue: str, symbol: str, side: str, qty: float, price: float, order_id: str, channel: str = None):
        await self._ensure_loaded()
        key = self._get_cache_key(venue, symbol)
        pos = self._get_position(venue, symbol)
        pos["venue"] = venue
        if channel:
            pos["channel"] = channel
        
        if side == "buy":
            if pos["side"] in ("flat", "long"):
                new_qty = pos["qty"] + qty
                pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                pos["qty"] = new_qty
                pos["side"] = "long" if new_qty > 0 else "flat"
            else:  # short -> reduce or flip
                if qty >= pos["qty"]:
                    # Closing short + going long
                    realized = pos["qty"] * (pos["avg_price"] - price)
                    pos["realized_pnl"] += realized
                    pos["qty"] = qty - pos["qty"]
                    pos["side"] = "long" if pos["qty"] > 0 else "flat"
                    pos["avg_price"] = price
                else:
                    # Reducing short
                    realized = qty * (pos["avg_price"] - price)
                    pos["realized_pnl"] += realized
                    pos["qty"] = pos["qty"] - qty
        else:  # sell
            if pos["side"] in ("flat", "short"):
                new_qty = pos["qty"] + qty
                pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                pos["qty"] = new_qty
                pos["side"] = "short" if new_qty > 0 else "flat"
            else:  # long -> reduce or flip
                if qty >= pos["qty"]:
                    # Closing long + going short
                    realized = pos["qty"] * (price - pos["avg_price"])
                    pos["realized_pnl"] += realized
                    pos["qty"] = qty - pos["qty"]
                    pos["side"] = "short" if pos["qty"] > 0 else "flat"
                    pos["avg_price"] = price
                else:
                    # Reducing long
                    realized = qty * (price - pos["avg_price"])
                    pos["realized_pnl"] += realized
                    pos["qty"] = pos["qty"] - qty
        
        pos["orders"].append({"id": order_id, "side": side, "qty": qty, "price": price, "ts": datetime.now(timezone.utc).isoformat()})
        
        # Persist to database
        if PERSISTENCE_AVAILABLE and self.persistence:
            try:
                await self.persistence.save_position({
                    "id": f"{venue}|{symbol}",
                    "venue": venue,
                    "symbol": symbol,
                    "channel": pos.get("channel", "unknown"),
                    "side": pos["side"],
                    "qty": pos["qty"],
                    "avg_price": pos["avg_price"],
                    "realized_pnl": pos.get("realized_pnl", 0.0),
                    "unrealized_pnl": pos.get("unrealized_pnl", 0.0),
                    "entry_time": datetime.now(timezone.utc),
                    "orders": pos["orders"]
                })
            except Exception as e:
                logger.warning(f"Failed to persist position: {e}")
    
    async def get_position(self, venue: str, symbol: str):
        await self._ensure_loaded()
        key = f"{venue}|{symbol}"
        return self._cache.get(key)
    
    def get_all_positions(self):
        """Return all positions (sync, for compatibility)."""
        if not self._loaded and PERSISTENCE_AVAILABLE and self.persistence:
            # Try to load synchronously for compatibility
            try:
                import asyncio
                if asyncio.get_event_loop().is_running():
                    # Can't await in sync context, return cache
                    pass
                else:
                    asyncio.run(self._ensure_loaded())
            except:
                pass
        return self._cache
    
    async def mark_to_market(self, prices: dict[tuple[str, str], float]) -> dict:
        """Update unrealized PnL using current prices. prices = {(venue, symbol): price}."""
        await self._ensure_loaded()
        total_unrealized = 0.0
        for key, pos in self._cache.items():
            if pos["qty"] == 0:
                pos["unrealized_pnl"] = 0.0
                continue
            
            venue, symbol = pos["venue"], key.split("|")[1] if "|" in key else key
            price = prices.get((venue, symbol))
            if price is None:
                continue
            
            if pos["side"] == "long":
                pos["unrealized_pnl"] = pos["qty"] * (price - pos["avg_price"])
            elif pos["side"] == "short":
                pos["unrealized_pnl"] = pos["qty"] * (pos["avg_price"] - price)
            else:
                pos["unrealized_pnl"] = 0.0
            
            total_unrealized += pos["unrealized_pnl"]
        
        # Persist PnL snapshot
        if PERSISTENCE_AVAILABLE and self.persistence:
            try:
                realized_total = sum(p.get("realized_pnl", 0) for p in self._cache.values())
                await self.persistence.append_pnl({
                    "timestamp": datetime.now(timezone.utc),
                    "total_pnl": total_unrealized + realized_total,
                    "realized_pnl": realized_total,
                    "unrealized_pnl": total_unrealized,
                    "by_channel": self.get_pnl_by_channel()
                })
            except Exception as e:
                logger.warning(f"Failed to persist PnL: {e}")
        
        return {
            "total_unrealized": total_unrealized,
            "total_realized": sum(p.get("realized_pnl", 0) for p in self._cache.values()),
            "positions": len([p for p in self._cache.values() if p.get("qty", 0) != 0])
        }
    
    def get_pnl_by_channel(self) -> dict:
        by_channel = {}
        for pos in self._cache.values():
            channel = pos.get("channel", "unknown")
            if channel not in by_channel:
                by_channel[channel] = {"realized": 0.0, "unrealized": 0.0, "positions": 0}
            by_channel[channel]["realized"] += pos.get("realized_pnl", 0)
            by_channel[channel]["unrealized"] += pos.get("unrealized_pnl", 0)
            if pos.get("qty", 0) != 0:
                by_channel[channel]["positions"] += 1
        return by_channel
    
    async def close_position(self, venue: str, symbol: str, price: float, order_id: str) -> float:
        await self._ensure_loaded()
        key = f"{venue}|{symbol}"
        pos = self._cache.get(key)
        if not pos or pos["qty"] == 0:
            return 0.0
        
        side = "sell" if pos["side"] == "long" else "buy"
        qty = pos["qty"]
        
        if side == "sell":
            realized = qty * (price - pos["avg_price"])
        else:
            realized = qty * (pos["avg_price"] - price)
        
        pos["realized_pnl"] += realized
        pos["qty"] = 0.0
        pos["side"] = "flat"
        pos["avg_price"] = 0.0
        pos["unrealized_pnl"] = 0.0
        pos["orders"].append({"id": order_id, "side": side, "qty": qty, "price": price, "ts": datetime.now(timezone.utc).isoformat(), "close": True})
        
        # Persist to database
        if PERSISTENCE_AVAILABLE and self.persistence:
            try:
                await self.persistence.save_position({
                    "id": f"{venue}|{symbol}",
                    "venue": venue,
                    "symbol": symbol,
                    "channel": pos.get("channel", "unknown"),
                    "side": pos["side"],
                    "qty": pos["qty"],
                    "avg_price": pos["avg_price"],
                    "realized_pnl": pos.get("realized_pnl", 0.0),
                    "unrealized_pnl": pos.get("unrealized_pnl", 0.0),
                    "entry_time": datetime.now(timezone.utc),
                    "orders": pos["orders"]
                })
            except Exception as e:
                logger.warning(f"Failed to persist position: {e}")
        
        return realized
    
    # Sync compatibility methods
    def get_position(self, venue: str, symbol: str):
        """Sync wrapper for get_position."""
        key = f"{venue}|{symbol}"
        return self._cache.get(key)
    
    def get_all_positions(self):
        return self._cache
    
    def close_position(self, venue: str, symbol: str, price: float, order_id: str) -> float:
        """Sync wrapper for close_position."""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # Can't await in sync context, create task
                return asyncio.run_coroutine_threadsafe(
                    self.close_position(venue, symbol, price, order_id), loop
                ).result(timeout=5)
            else:
                return asyncio.run(self.close_position(venue, symbol, price, order_id))
        except:
            return 0.0
    
    def update(self, venue: str, symbol: str, side: str, qty: float, price: float, order_id: str, channel: str = None):
        """Sync wrapper for update."""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                return asyncio.run_coroutine_threadsafe(
                    self.update(venue, symbol, side, qty, price, order_id, channel), loop
                ).result(timeout=5)
            else:
                return asyncio.run(self.update(venue, symbol, side, qty, price, order_id, channel))
        except:
            # Fallback to cache-only update
            key = f"{venue}|{symbol}"
            pos = self._get_position(venue, symbol)
            # ... (same logic as async update but without persistence)
            pos["venue"] = venue
            if channel:
                pos["channel"] = channel
            
            if side == "buy":
                if pos["side"] in ("flat", "long"):
                    new_qty = pos["qty"] + qty
                    pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                    pos["qty"] = new_qty
                    pos["side"] = "long" if new_qty > 0 else "flat"
                else:  # short -> reduce or flip
                    if qty >= pos["qty"]:
                        realized = pos["qty"] * (pos["avg_price"] - price)
                        pos["realized_pnl"] += realized
                        pos["qty"] = qty - pos["qty"]
                        pos["side"] = "long" if pos["qty"] > 0 else "flat"
                        pos["avg_price"] = price
                    else:
                        realized = qty * (pos["avg_price"] - price)
                        pos["realized_pnl"] += realized
                        pos["qty"] = pos["qty"] - qty
            else:  # sell
                if pos["side"] in ("flat", "short"):
                    new_qty = pos["qty"] + qty
                    pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                    pos["qty"] = new_qty
                    pos["side"] = "short" if new_qty > 0 else "flat"
                else:  # long -> reduce or flip
                    if qty >= pos["qty"]:
                        realized = pos["qty"] * (price - pos["avg_price"])
                        pos["realized_pnl"] += realized
                        pos["qty"] = qty - pos["qty"]
                        pos["side"] = "short" if pos["qty"] > 0 else "flat"
                        pos["avg_price"] = price
                    else:
                        realized = qty * (price - pos["avg_price"])
                        pos["realized_pnl"] += realized
                        pos["qty"] = pos["qty"] - qty
            
            pos["orders"].append({"id": order_id, "side": side, "qty": qty, "price": price, "ts": datetime.now(timezone.utc).isoformat()})
            return pos


class RiskManager:
    """Risk controls: max position notional, max leverage, daily drawdown halt, per-channel limits."""
    
    def __init__(self, max_position_notional=0, max_leverage=0, daily_drawdown_halt_pct=0,
                 channel_limits: dict = None, kelly_fraction: float = 0.5):
        self.max_position_notional = max_position_notional
        self.max_leverage = max_leverage
        self.daily_drawdown_halt_pct = daily_drawdown_halt_pct
        self.channel_limits = channel_limits or {
            "funding_arb": {"max_notional": 50000, "max_positions": 5},
            "triangular": {"max_notional": 20000, "max_positions": 3},
            "depeg": {"max_notional": 10000, "max_positions": 2},
            "xspot": {"max_notional": 30000, "max_positions": 4},
            "dated_basis": {"max_notional": 50000, "max_positions": 3},
            "xfund_live": {"max_notional": 30000, "max_positions": 3},
            "basis_dated_live": {"max_notional": 50000, "max_positions": 2},
            "graduated": {"max_notional": 100000, "max_positions": 5},
        }
        self.kelly_fraction = kelly_fraction
        self.starting_equity = None
        self.daily_pnl = 0.0
        self.day_start = datetime.now(timezone.utc).date()
        self.channel_pnl = {k: 0.0 for k in self.channel_limits.keys()}
        self.channel_positions = {k: 0 for k in self.channel_limits.keys()}
    
    def _reset_daily(self):
        today = datetime.now(timezone.utc).date()
        if today != self.day_start:
            self.day_start = today
            self.daily_pnl = 0.0
            self.channel_pnl = {k: 0.0 for k in self.channel_limits.keys()}
    
    def set_starting_equity(self, equity: float):
        if self.starting_equity is None:
            self.starting_equity = equity
    
    def update_pnl(self, pnl_delta: float, channel: str = None):
        self._reset_daily()
        self.daily_pnl += pnl_delta
        if channel and channel in self.channel_pnl:
            self.channel_pnl[channel] += pnl_delta
    
    def check_drawdown_halt(self) -> bool:
        """Return True if trading should be halted due to drawdown."""
        if self.daily_drawdown_halt_pct <= 0 or self.starting_equity is None or self.starting_equity <= 0:
            return False
        drawdown_pct = (-self.daily_pnl / self.starting_equity) * 100 if self.daily_pnl < 0 else 0
        return drawdown_pct >= self.daily_drawdown_halt_pct
    
    def check_position_notional(self, new_notional: float) -> bool:
        if self.max_position_notional <= 0:
            return True
        return new_notional <= self.max_position_notional
    
    def check_leverage(self, notional: float, equity: float) -> bool:
        if self.max_leverage <= 0 or equity <= 0:
            return True
        return (notional / equity) <= self.max_leverage
    
    def check_channel_limit(self, channel: str, new_notional: float) -> tuple[bool, str | None]:
        """Check per-channel notional and position limits."""
        if channel not in self.channel_limits:
            return True, None
        
        limits = self.channel_limits[channel]
        
        # Check notional
        if limits.get("max_notional", 0) > 0:
            current_channel_notional = self._get_channel_notional(channel)
            if current_channel_notional + new_notional > limits["max_notional"]:
                return False, f"Channel {channel} notional limit exceeded: {current_channel_notional + new_notional:.0f} > {limits['max_notional']}"
        
        # Check position count
        if limits.get("max_positions", 0) > 0:
            if self.channel_positions.get(channel, 0) >= limits["max_positions"]:
                return False, f"Channel {channel} max positions reached: {self.channel_positions.get(channel, 0)} >= {limits['max_positions']}"
        
        return True, None
    
    def _get_channel_notional(self, channel: str) -> float:
        """Get current notional for a channel (placeholder - would query positions)."""
        return 0.0
    
    def register_position(self, channel: str):
        """Register a new position for a channel."""
        if channel in self.channel_positions:
            self.channel_positions[channel] += 1
    
    def unregister_position(self, channel: str):
        """Unregister a closed position for a channel."""
        if channel in self.channel_positions and self.channel_positions[channel] > 0:
            self.channel_positions[channel] -= 1
    
    def calculate_kelly_size(self, edge_bp: float, win_rate: float = 0.55, avg_win: float = 1.0, avg_loss: float = 1.0) -> float:
        """Calculate Kelly-optimal position size as fraction of equity."""
        if self.starting_equity is None or self.starting_equity <= 0:
            return 0.0
        
        # Kelly formula: f = (p * b - q) / b where p=win_rate, b=avg_win/avg_loss
        b = avg_win / avg_loss if avg_loss > 0 else 1.0
        p = win_rate
        q = 1 - p
        kelly = (p * b - q) / b
        
        # Apply fraction and cap
        kelly = max(0, min(kelly * self.kelly_fraction, 0.25))  # Cap at 25% of equity
        return kelly * self.starting_equity
    
    def get_risk_metrics(self) -> dict:
        """Get current risk metrics for monitoring."""
        return {
            "daily_pnl": self.daily_pnl,
            "daily_drawdown_pct": (-self.daily_pnl / self.starting_equity * 100) if self.starting_equity and self.daily_pnl < 0 else 0,
            "drawdown_halt": self.check_drawdown_halt(),
            "channel_pnl": self.channel_pnl.copy(),
            "channel_positions": self.channel_positions.copy(),
        }


class OrderExecutor:
    """Execute orders via CCXT with idempotency and risk checks."""
    
    def __init__(self, risk_manager: RiskManager, position_tracker: PositionTracker, verbose=False):
        self.risk = risk_manager
        self.positions = position_tracker
        self.verbose = verbose
    
    def _estimate_notional(self, symbol: str, qty: float, price: float | None, side: str) -> float:
        """Estimate notional value of an order."""
        if price:
            return abs(qty * price)
        return 0.0
    
    def _check_risk(self, venue: str, symbol: str, side: str, qty: float, price: float | None, notional: float, channel: str = None) -> tuple[bool, str | None]:
        """Check all risk controls. Returns (allowed, error_msg)."""
        if self.risk.check_drawdown_halt():
            return False, "Daily drawdown halt triggered"
        
        # Check position notional
        current_pos = self.positions.get_position(venue, symbol)
        current_notional = 0.0
        if current_pos:
            current_notional = abs(current_pos["qty"] * (current_pos.get("avg_price", 0) or 0))
        
        order_notional = self._estimate_notional(symbol, qty, price, side)
        new_notional = current_notional + order_notional
        if not self.risk.check_position_notional(new_notional):
            return False, f"Max position notional exceeded: {new_notional:.0f} > {self.max_position_notional}"
        
        # Check channel-specific limits
        if channel:
            allowed, err = self.risk.check_channel_limit(channel, notional)
            if not allowed:
                return False, err
        
        return True, None
    
    def place_order(self, channel: str, venue: str, symbol: str, side: str, qty: float, 
                    order_type: str = "market", price: float | None = None,
                    reduce_only: bool = False, params: dict | None = None) -> dict | None:
        """Place an order with idempotency and risk checks."""
        
        # Generate idempotency key
        params_hash = hashlib.sha256(json.dumps({
            "venue": venue, "symbol": symbol, "side": side, "qty": qty,
            "type": order_type, "price": price, "reduce_only": reduce_only
        }).encode()).hexdigest()[:16]
        idem_key = _idempotency_key(channel, symbol, side, params_hash)
        
        # Check idempotency
        existing_order_id = _load_idempotency(idem_key)
        if existing_order_id:
            if self.verbose:
                print(f"  [exec] Order already placed (idempotent): {existing_order_id}")
            return {"id": existing_order_id, "idempotent": True}
        
        # Risk checks
        notional = self._estimate_notional(symbol, qty, price, side)
        allowed, err = self._check_risk(venue, symbol, "buy" if side == "buy" else "sell", qty, price, notional, channel)
        if not allowed:
            if self.verbose:
                print(f"  [exec] Risk check failed: {err}")
            return {"error": err}
        
        # Get exchange client - determine market type from symbol
        market_type = "spot"
        if ":USDT" in symbol or "/USDT:USDT" in symbol:
            market_type = "perp"
        elif any(x in symbol for x in ["-", "DELIVERY", "delivery"]):
            market_type = "delivery"
        
        try:
            exchange = get_exch(venue, market_type)
        except Exception as e:
            return {"error": f"Failed to get exchange {venue} ({market_type}): {e}"}
        
        # Build order params
        ccxt_params = {"reduceOnly": reduce_only}
        if params:
            ccxt_params.update(params)
        
        # Generate client order ID for idempotency
        client_order_id = f"{channel}_{int(time.time()*1000)}_{uuid.uuid4().hex[:8]}"
        ccxt_params["clientOrderId"] = client_order_id
        
        try:
            if self.verbose:
                print(f"  [exec] Placing {side} {qty} {symbol} @ {price or 'market'} on {venue}")
            
            # Place order via CCXT
            if order_type == "market":
                order = exchange.create_market_order(symbol, side, qty, None, ccxt_params)
            elif order_type == "limit":
                if price is None:
                    return {"error": "Limit order requires price"}
                order = exchange.create_limit_order(symbol, side, qty, price, ccxt_params)
            else:
                return {"error": f"Unsupported order type: {order_type}"}
            
            order_id = order.get("id") or order.get("orderId") or client_order_id
            
            # Save idempotency key
            _save_idempotency(idem_key, order_id, {
                "channel": channel,
                "venue": venue,
                "symbol": symbol,
                "side": side,
                "qty": qty,
                "price": price,
                "type": order_type,
                "reduce_only": reduce_only,
                "ts": datetime.now(timezone.utc).isoformat()
            })
            
            # Track position
            fill_price = float(order.get("average", order.get("price", price or 0)))
            filled_qty = float(order.get("filled", order.get("amount", qty)))
            self.positions.update(venue, symbol, "buy" if side == "buy" else "sell", filled_qty, fill_price, order_id, channel)
            
            # Register position with risk manager
            self.risk.register_position(channel)
            
            if self.verbose:
                print(f"  [exec] Order placed: {order_id} @ {fill_price}")
            
            return {"id": order_id, "price": fill_price, "filled": filled_qty, "raw": order}
        
        except ccxt.InsufficientFunds as e:
            return {"error": f"Insufficient funds: {e}"}
        except ccxt.InvalidOrder as e:
            return {"error": f"Invalid order: {e}"}
        except ccxt.NetworkError as e:
            return {"error": f"Network error: {e}"}
        except Exception as e:
            return {"error": f"Order failed: {e}"}
    
    def cancel_order(self, venue: str, order_id: str, symbol: str) -> dict:
        try:
            market_type = "perp" if (":USDT" in symbol or "/USDT:USDT" in symbol) else "spot"
            exchange = get_exch(venue, market_type)
            result = exchange.cancel_order(order_id, symbol)
            return {"success": True, "result": result}
        except Exception as e:
            return {"error": str(e)}
    
    def cancel_all_orders(self, venue: str, symbol: str) -> dict:
        try:
            market_type = "perp" if (":USDT" in symbol or "/USDT:USDT" in symbol) else "spot"
            exchange = get_exch(venue, market_type)
            open_orders = exchange.fetch_open_orders(symbol)
            results = []
            for order in open_orders:
                try:
                    exchange.cancel_order(order["id"], symbol)
                    results.append({"id": order["id"], "success": True})
                except Exception as e:
                    results.append({"id": order["id"], "success": False, "error": str(e)})
            return {"success": True, "results": results}
        except Exception as e:
            return {"error": str(e)}


class ExecutionEngine:
    """Main execution engine that ties profit_monitor signals to order execution."""
    
    def __init__(self, risk_config: dict = None, verbose=False):
        self.verbose = verbose
        self.risk = RiskManager(
            max_position_notional=risk_config.get("max_position_notional", 0) if risk_config else 0,
            max_leverage=risk_config.get("max_leverage", 0) if risk_config else 0,
            daily_drawdown_halt_pct=risk_config.get("daily_drawdown_halt_pct", 0) if risk_config else 0,
        )
        self.positions = PositionTracker()
        self.executor = OrderExecutor(self.risk, self.positions, verbose=verbose)
        self.verbose = verbose
        
        # Load starting equity from first account
        self._init_starting_equity()
        
        # Phase A3: Initialize ML enhancements
        if ML_ENHANCER_AVAILABLE:
            self._ml_enhancer = MLEnhancer(self)
            self._ml_enhancer.init_ml_enhancements(
                enable_regime=True,
                enable_feature_expansion=True,
                enable_auto_retrain=True,
                enable_monitoring=True
            )
    
    def _init_starting_equity(self):
        """Initialize starting equity from first available account."""
        try:
            for venue in VENUES:
                ex = get_exch(venue, "spot")
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def _place_order(self, channel: str, venue: str, symbol: str, side: str, qty: float, 
                     order_type: str = "market", price: float | None = None) -> dict:
        """Place a single order with risk checks."""
        return self.executor.place_order("funding_arb", venue, symbol, side, qty, "market", None, False, None)
    
    def _execute_triangular(self, signal: str) -> dict:
        """Execute triangular arbitrage: 3-leg atomic trade within Binance spot.
        Signal format: 'TRIANGULAR ETH 12.3bp net ($50k)'"""
        import re
        match = re.search(r'TRIANGULAR\s+(\w+)\s+([\d.]+)bp\s+net\s+\(\$(\d+)k\)', signal)
        if not match:
            return {"action": "triangular", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, edge_bp, depth_k = match.groups()
        edge_bp = float(edge_bp)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing triangular: {symbol} edge={edge_bp:.1f}bp depth=${depth/1e3:.0f}k")
        
        if edge_bp <= MIN_NET * 1e4:
            return {"action": "triangular", "status": "edge_too_small", "edge_bp": edge_bp}
        
        if depth < MIN_DEPTH:
            return {"action": "triangular", "status": "insufficient_depth", "depth": depth}
        
        try:
            # Triangular arb on Binance: ETH/USDT -> ETH/BTC -> BTC/USDT
            ex = get_exch("binance", "spot")
            sym_eth_usdt = spot(symbol)
            sym_eth_btc = f"{symbol}/BTC"
            sym_btc_usdt = "BTC/USDT"
            
            ts = ex.fetch_tickers([sym_eth_usdt, sym_eth_btc, sym_btc_usdt])
            
            # Forward: USDT -> ETH -> BTC -> USDT
            eth_usdt_bid = ts[sym_eth_usdt].get("bid", 0)
            eth_btc_bid = ts[sym_eth_btc].get("bid", 0)
            btc_usdt_bid = ts[sym_btc_usdt].get("bid", 0)
            
            eth_usdt_ask = ts[sym_eth_usdt].get("ask", 0)
            eth_btc_ask = ts[sym_eth_btc].get("ask", 0)
            btc_usdt_ask = ts[sym_btc_usdt].get("ask", 0)
            
            if not all([eth_usdt_bid, eth_btc_bid, btc_usdt_bid, eth_usdt_ask, eth_btc_ask, btc_usdt_ask]):
                return {"action": "triangular", "status": "missing_prices"}
            
            fee = (1 - VENUES["binance"]) ** 3
            fwd = (1 / eth_usdt_ask) * eth_btc_bid * btc_usdt_bid * fee - 1
            rev = (1 / btc_usdt_ask) * (1 / eth_btc_ask) * eth_usdt_bid * fee - 1
            edge = max(fwd, rev)
            
            if edge <= MIN_NET:
                return {"action": "triangular", "status": "edge_too_small", "edge_bp": edge * 1e4}
            
            # Check depth
            dep = min(
                book_depth(get_exch("binance", "spot"), spot(symbol)),
                book_depth(get_exch("binance", "spot"), f"{symbol}/BTC"),
                book_depth(get_exch("binance", "spot"), "BTC/USDT")
            )
            if dep < MIN_DEPTH:
                return {"action": "triangular", "status": "insufficient_depth", "depth": dep}
            
            # Execute: forward or reverse depending on which edge is larger
            results = []
            if fwd > rev:
                # Forward: USDT -> ETH -> BTC -> USDT
                # 1. Buy ETH/USDT (market buy)
                # 2. Sell ETH/BTC (market sell)
                # 4. Sell BTC/USDT (market sell)
                qty = NOTIONAL / get_exch("binance", "spot").fetch_ticker(spot(symbol)).get("last", 0)
                if qty > 0:
                    result1 = self.executor.place_order("triangular", "binance", spot(symbol), "buy", qty)
                    result2 = self.executor.place_order("triangular", "binance", f"{symbol}/BTC", "sell", qty)
                    result3 = self.executor.place_order("triangular", "binance", "BTC/USDT", "sell", qty)
                    return {"action": "triangular", "status": "executed", "direction": "forward", "results": [result1, result2, result3]}
            else:
                # Reverse: USDT -> BTC -> ETH -> USDT
                qty = NOTIONAL / get_exch("binance", "spot").fetch_ticker("BTC/USDT").get("last", 1)
                if qty > 0:
                    result1 = self.executor.place_order("triangular", "binance", "BTC/USDT", "buy", qty)
                    result2 = self.executor.place_order("triangular", "binance", f"{symbol}/BTC", "buy", qty)
                    result3 = self.executor.place_order("triangular", "binance", spot(symbol), "sell", qty)
                    return {"action": "triangular", "status": "executed", "direction": "reverse", "results": [result1, result2, result3]}
                    
        except Exception as e:
            return {"action": "triangular", "status": "error", "error": str(e)}
    
    def _execute_depeg(self, signal: str) -> dict:
        """Execute stablecoin depeg mean-revert capture.
        Signal format: 'DEPEG FDUSD/USDT 10.0bp net-revert ($621k)'"""
        import re
        match = re.search(r'DEPEG\s+(\w+/\w+)\s+([\d.]+)bp\s+net-revert\s+\(\$(\d+)k\)', signal)
        if not match:
            return {"action": "depeg", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, net_bp, depth_k = match.groups()
        net_bp = float(net_bp)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing depeg: {symbol} net={net_bp:.1f}bp depth=${depth/1e3:.0f}k")
        
        if net_bp <= MIN_NET * 1e4:
            return {"action": "depeg", "status": "edge_too_small", "edge_bp": net_bp}
        
        if depth < MIN_DEPTH:
            return {"action": "depeg", "status": "insufficient_depth", "depth": depth}
        
        try:
            ex = get_exch("binance", "spot")
            sym = symbol
            ts = ex.fetch_ticker(symbol)
            bid = ts.get("bid", 0)
            ask = ts.get("ask", 0)
            
            if not bid or not ask:
                return {"action": "depeg", "status": "missing_prices"}
            
            # Determine direction: buy if ask < 1 (below peg), sell if bid > 1 (above peg)
            if ask < 1:
                # Buy below peg, expect reversion to 1
                qty = NOTIONAL / ts.get("ask", 1)
                result = self.executor.place_order("stable_depeg", "binance", symbol, "buy", NOTIONAL / ts.get("ask", 1))
                return {"action": "depeg", "status": "executed", "symbol": symbol, "direction": "buy_below_peg", "result": result}
            elif bid > 1:
                # Sell above peg, expect reversion
                qty = NOTIONAL / ts.get("bid", 1)
                result = self.executor.place_order("stable_depeg", "binance", symbol, "sell", NOTIONAL / ts.get("bid", 1))
                return {"action": "depeg", "status": "executed", "symbol": symbol, "direction": "sell_above_peg", "result": result}
            else:
                return {"action": "depeg", "status": "at_peg_no_opportunity"}
                
        except Exception as e:
            return {"action": "depeg", "status": "error", "error": str(e)}
    
    def _execute_xspot(self, signal: str) -> dict:
        """Execute cross-venue spot price arbitrage.
        Signal format: 'XSPOT ETH 12.3bp buy binance/sell bybit ($50k, needs inventory)'"""
        import re
        match = re.search(r'XSPOT\s+(\w+)\s+([\d.]+)bp\s+buy\s+(\w+)/sell\s+(\w+)\s+\(\$(\d+)k', signal)
        if not match:
            return {"action": "xspot", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, edge_bp, buy_venue, sell_venue, depth_k = match.groups()
        edge_bp = float(edge_bp)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing xspot: {symbol} edge={edge_bp:.1f}bp buy {buy_venue}/sell {sell_venue}")
        
        if edge_bp <= MIN_NET * 1e4:
            return {"action": "xspot", "status": "edge_too_small", "edge_bp": edge_bp}
        
        if depth < MIN_DEPTH:
            return {"action": "xspot", "status": "insufficient_depth", "depth": depth}
        
        try:
            buy_ex = get_exch(buy_venue, "spot")
            sell_ex = get_exch(sell_venue, "spot")
            sym = spot(symbol)
            
            # Verify prices
            buy_ticker = buy_ex.fetch_ticker(spot(symbol))
            sell_ticker = sell_ex.fetch_ticker(spot(symbol))
            
            buy_price = buy_ticker.get("ask", 0)
            sell_price = sell_ticker.get("bid", 0)
            
            if not buy_price or not sell_price or buy_price >= sell_price:
                return {"action": "xspot", "status": "no_opportunity"}
            
            # Check depth
            dep = min(book_depth(buy_ex, spot(symbol)), book_depth(sell_ex, spot(symbol)))
            if dep < MIN_DEPTH:
                return {"action": "xspot", "status": "insufficient_depth", "depth": dep}
            
            # Check if we have inventory on sell venue (placeholder - would need balance check)
            # For paper trading, assume we have inventory
            avg_price = (buy_ticker.get("ask", 0) + sell_ticker.get("bid", 0)) / 2
            qty = NOTIONAL / avg_price
            
            results = []
            # Buy on cheaper venue
            result_buy = self.executor.place_order("xspot", buy_venue, spot(symbol), "buy", qty)
            # Sell on expensive venue
            result_sell = self.executor.place_order("xspot", sell_venue, spot(symbol), "sell", qty)
            
            return {"action": "xspot", "symbol": symbol, "buy_venue": "binance", "sell_venue": "bybit", "results": [
                ("buy", "binance", "buy_result"),
                ("sell", "bybit", "sell_result")
            ]}
        except Exception as e:
            return {"action": "xspot", "status": "error", "error": str(e)}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        """Execute dated futures basis (cash & carry).
        Signal format: 'DATED-BASIS BTC 4.3%/yr net cash&carry 33d ($50k)'"""
        import re
        match = re.search(r'(DATED-BASIS|BASIS-DATED)\s+(\w+)\s+([\d.]+)%/yr\s+net\s+cash&carry\s+(\d+)d\s+\(\$(\d+)k\)', signal)
        if not match:
            return {"action": "dated_basis", "status": "parse_failed", "signal": signal[:100]}
        
        # match.groups() = (prefix, ccy, net_apy, days, depth_k)
        prefix, ccy, net_apy, days, depth_k = match.groups()
        net_apy = float(net_apy)
        days = int(days)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing dated basis: {ccy} net_apy={net_apy:.1f}% days={days} depth=${depth/1e3:.0f}k")
        
        if net_apy <= MIN_BASIS_ANN:
            return {"action": "dated_basis", "status": "apy_too_low", "apy": net_apy}
        
        if depth < MIN_DEPTH:
            return {"action": "dated_basis", "status": "insufficient_depth", "depth": depth}
        
        try:
            import ccxt
            dm = get_exch("binance", "delivery")
            bs = get_exch("binance", "spot")
            
            sp = (bs.fetch_ticker(spot(ccy)) or {}).get("last")
            if not sp:
                return {"action": "dated_basis", "status": "no_spot_price"}
            
            # Find matching delivery future
            for s, m in dm.markets.items():
                if not (m.get("future") and m.get("base") == ccy and m.get("expiry")
                        and f"{ccy}/USDT:USDT-" in s):
                    continue
                days_left = (m["expiry"] / 1000 - E.now_ts()) / 86400
                if not (20 < days_left < 220):
                    continue
                
                try:
                    fut = dm.fetch_ticker(s).get("last")
                except Exception:
                    continue
                if not fut:
                    continue
                
                gross = (fut - sp) / sp
                net = gross - 3 * VENUES["binance"]
                net_ann = net * 365 / days
                
                if net_ann <= MIN_BASIS_ANN:
                    continue
                
                dep = min(book_depth(bs, spot(ccy)), book_depth(dm, s))
                if dep < MIN_DEPTH:
                    continue
                
                # Execute: long spot + short delivery future
                # This requires inventory management - for paper trading, just signal
                return {
                    "action": "dated_basis",
                    "status": "ready",
                    "ccy": ccy,
                    "days": int(days_left),
                    "net_apy": net_ann,
                    "legs": [
                        {"symbol": spot(ccy), "side": "buy", "qty": "calculated"},
                        {"symbol": s, "side": "sell", "qty": "calculated"}
                    ]
                }
            
            return {"action": "dated_basis", "status": "no_suitable_contract"}
            
        except Exception as e:
            return {"action": "dated_basis", "status": "error", "error": str(e)}

    def process_signals(self, signals: list[str]) -> list[dict]:
        """Process a list of signals and return execution results."""
        results = []
        for signal in signals:
            if signal.startswith("TRIANGULAR"):
                result = self._execute_triangular(signal)
            elif signal.startswith("DEPEG"):
                result = self._execute_depeg(signal)
            elif signal.startswith("XSPOT"):
                result = self._execute_xspot(signal)
            elif signal.startswith("DATED-BASIS") or signal.startswith("BASIS-DATED") and "LIVE" not in signal:
                result = self._execute_dated_basis(signal)
            elif signal.startswith("BASIS-DATED-LIVE"):
                result = self._execute_basis_dated_live(signal)
            elif signal.startswith("FUNDING"):
                result = self._execute_funding(signal)
            elif signal.startswith("XFUND"):
                result = self._execute_xfund_live(signal)
            elif signal.startswith("GRADUATED"):
                result = self._execute_graduated(signal)
            else:
                result = {"action": "unknown", "status": "not_implemented", "signal": signal[:80]}
            
            results.append({"signal": signal, "result": result})
        
        return results

    def _execute_funding(self, signal: str) -> dict:
        """Execute funding rate arbitrage (perp vs spot).
        Signal format: 'FUNDING-ARB BTC 5%/yr short bybit/binance (be 1.5d, $50k)'"""
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+([\d.]+)%/yr\s+short\s+(\w+)/(\w+)\s+\(be\s+([\d.]+)d,\s+\$(\d+)k\)', signal)
        if not match:
            return {"action": "funding", "status": "parse_failed", "signal": signal[:100]}
        
        ccy, ann, short_venue, long_venue, be_days, depth_k = match.groups()
        ann = float(ann)
        be_days = float(be_days)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing funding arb: {ccy} ann={ann:.1f}% short={short_venue} long={long_venue} be={be_days:.1f}d depth=${depth/1e3:.0f}k")
        
        if depth < MIN_DEPTH:
            return {"action": "funding", "status": "insufficient_depth", "depth": depth}
        
        # This would use the existing funding arb logic
        return {"action": "funding", "status": "ready", "ccy": ccy, "ann": ann, "short": short_venue, "long": long_venue}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        """Execute cross-venue funding arbitrage.
        Signal format: 'XFUND-LIVE ETH $+12.50 est PnL ($75k depth)'"""
        import re
        match = re.search(r'XFUND-LIVE\s+(\w+)\s+\$([+\-\d.]+)\s+est\s+PnL\s+\(\$(\d+)k\s+depth\)', signal)
        if not match:
            return {"action": "xfund_live", "status": "parse_failed", "signal": signal[:100]}
        
        ccy, est_pnl, depth_k = match.groups()
        est_pnl = float(est_pnl)
        depth = float(depth_k) * 1000
        
        if self.verbose:
            print(f"[exec] Executing xfund live: {ccy} est_pnl=${est_pnl:.2f} depth=${depth/1e3:.0f}k")
        
        if depth < MIN_DEPTH:
            return {"action": "xfund_live", "status": "insufficient_depth", "depth": depth}
        
        return {"action": "xfund_live", "status": "ready", "ccy": ccy, "est_pnl": est_pnl}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        """Execute live dated basis position management.
        Signal format: 'BASIS-DATED-LIVE BTC $+12.50 est PnL 5.2%/yr'"""
        import re
        match = re.search(r'BASIS-DATED-LIVE\s+(\w+)\s+\$([+\-\d.]+)\s+est\s+PnL\s+([\d.]+)%/yr', signal)
        if not match:
            return {"action": "basis_dated_live", "status": "parse_failed", "signal": signal[:100]}
        
        ccy, est_pnl, apy = match.groups()
        est_pnl = float(est_pnl)
        apy = float(apy)
        
        if self.verbose:
            print(f"[exec] Executing basis dated live: {ccy} est_pnl=${est_pnl:.2f} apy={apy:.1f}%")
        
        # This would check if position should be closed/rolled
        return {"action": "basis_dated_live", "status": "ready", "ccy": ccy, "est_pnl": est_pnl, "apy": apy}
    
    def _execute_graduated(self, signal: str) -> dict:
        """Execute graduated edge (promoted from paper to live).
        Signal format: 'GRADUATED ETH perp_basis — beats control + gate'"""
        import re
        match = re.search(r'GRADUATED\s+(\w+)\s+(\w+)\s+—\s+beats\s+control\s+\+\s+gate', signal)
        if not match:
            return {"action": "graduated", "status": "parse_failed", "signal": signal[:100]}
        
        ccy, edge_type = match.groups()
        
        if self.verbose:
            print(f"[exec] Executing graduated: {ccy} {edge_type}")
        
        return {"action": "graduated", "status": "ready", "ccy": ccy, "edge_type": edge_type}

    def update_mark_to_market(self) -> dict:
        """Fetch current prices and update unrealized PnL for all positions."""
        prices = {}
        all_positions = self.positions.get_all_positions()
        
        # Collect unique (venue, symbol) pairs
        pairs = set()
        for key, pos in all_positions.items():
            if pos.get("qty", 0) != 0:
                venue = pos.get("venue", "")
                symbol = key.split("|")[1] if "|" in key else key
                pairs.add((venue, symbol))
        
        # Fetch prices for each pair
        for venue, symbol in pairs:
            try:
                market_type = "perp" if (":USDT" in symbol or "/USDT:USDT" in symbol) else "spot"
                ex = get_exch(venue, market_type)
                ticker = ex.fetch_ticker(symbol)
                price = ticker.get("last", ticker.get("close", 0))
                if price:
                    prices[(venue, symbol)] = price
            except Exception:
                pass
        
        return self.positions.mark_to_market(prices)
    
    def get_pnl_attribution(self) -> dict:
        """Get PnL breakdown by channel and strategy."""
        self.update_mark_to_market()
        
        by_channel = self.positions.get_pnl_by_channel()
        risk_metrics = self.risk.get_risk_metrics()
        
        total_realized = sum(v["realized"] for v in by_channel.values())
        total_unrealized = sum(v["unrealized"] for v in by_channel.values())
        
        return {
            "total_realized": total_realized,
            "total_unrealized": total_unrealized,
            "total_pnl": total_realized + total_unrealized,
            "by_channel": by_channel,
            "risk_metrics": risk_metrics,
            "positions": len([p for p in self.positions.get_all_positions().values() if p.get("qty", 0) != 0])
        }
    
    def auto_hedge_delta(self, target_delta: float = 0.0, max_notional: float = 10000) -> list[dict]:
        """Auto-hedge delta exposure across venues using perp futures.
        
        For each venue with net delta != target, place offsetting perp position.
        """
        results = []
        all_positions = self.positions.get_all_positions()
        
        # Calculate delta per venue (simplified: spot = 1 delta per unit, perp = 1 delta per unit)
        venue_deltas = {}
        for key, pos in all_positions.items():
            if pos.get("qty", 0) == 0:
                continue
            venue = pos.get("venue", "")
            symbol = key.split("|")[1] if "|" in key else key
            delta = pos["qty"] if pos["side"] == "long" else -pos["qty"]
            venue_deltas[venue] = venue_deltas.get(venue, 0) + delta
        
        # Hedge each venue
        for venue, delta in venue_deltas.items():
            if abs(delta) < 0.001:
                continue
            
            # Determine hedge symbol (BTC or ETH perp)
            hedge_symbol = "BTC/USDT:USDT" if "BTC" in str(venue_deltas) else "ETH/USDT:USDT"
            
            # Calculate hedge size
            hedge_qty = -delta  # Opposite direction
            if abs(hedge_qty) * 50000 > max_notional:  # Rough price estimate
                hedge_qty = (max_notional / 50000) * (1 if hedge_qty > 0 else -1)
            
            if abs(hedge_qty) < 0.001:
                continue
            
            side = "sell" if hedge_qty > 0 else "buy"
            hedge_qty = abs(hedge_qty)
            
            try:
                result = self.executor.place_order("auto_hedge", venue, hedge_symbol, side, hedge_qty, 
                                                   order_type="market", reduce_only=False)
                results.append({
                    "venue": venue,
                    "delta_before": delta,
                    "hedge_symbol": hedge_symbol,
                    "hedge_side": side,
                    "hedge_qty": hedge_qty,
                    "result": result
                })
            except Exception as e:
                results.append({
                    "venue": venue,
                    "error": str(e)
                })
        
        return results
    
    def check_and_halt(self) -> bool:
        """Check if trading should be halted. Returns True if halted."""
        if self.risk.check_drawdown_halt():
            if self.verbose:
                print(f"[exec] TRADING HALTED: Daily drawdown limit reached")
            # Cancel all open orders
            for venue in VENUES:
                try:
                    self.executor.cancel_all_orders(venue, "")
                except Exception:
                    pass
            return True
        return False
    
    def get_status(self) -> dict:
        """Get comprehensive engine status for monitoring."""
        pnl = self.get_pnl_attribution()
        
        return {
            "running": not self.risk.check_drawdown_halt(),
            "starting_equity": self.risk.starting_equity,
            "daily_pnl": self.risk.daily_pnl,
            "drawdown_pct": (-self.risk.daily_pnl / self.risk.starting_equity * 100) if self.risk.starting_equity and self.risk.daily_pnl < 0 else 0,
            "channel_positions": self.risk.channel_positions,
            "channel_pnl": self.risk.channel_pnl,
            "total_pnl": pnl["total_pnl"],
            "total_realized": pnl["total_realized"],
            "total_unrealized": pnl["total_unrealized"],
            "open_positions": pnl["positions"],
            "by_channel": pnl["by_channel"]
        }


def run_execution_engine(risk_config: dict = None, verbose=False, once=False):
    """Standalone entry point for running execution_engine directly."""
    engine = ExecutionEngine(risk_config=risk_config, verbose=verbose)
    
    if once:
        # For testing, just print status
        print("[exec] Execution engine initialized (once mode)")
        return engine
    
    # Continuous mode would loop here
    print("[exec] Execution engine running in continuous mode")
    return engine


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Execution Engine")
    parser.add_argument("--risk-notional", type=float, default=0, help="Max position notional (USD)")
    parser.add_argument("--risk-leverage", type=float, default=0, help="Max leverage")
    parser.add_argument("--risk-drawdown", type=float, default=0, help="Daily drawdown halt percent")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    args = parser.parse_args()
    
    risk_config = {}
    if args.risk_notional > 0:
        risk_config["max_position_notional"] = args.risk_notional
    if args.risk_leverage > 0:
        risk_config["max_leverage"] = args.risk_leverage
    if args.risk_drawdown > 0:
        risk_config["daily_drawdown_halt_pct"] = args.risk_drawdown
    
    run_execution_engine(risk_config=risk_config, verbose=args.verbose, once=args.once)


# ============================================================================
# PHASE 5: Prometheus Metrics & OpenAlice Guardian Health Integration
# ============================================================================

try:
    from prometheus_client import Counter, Gauge, Histogram, CollectorRegistry, generate_latest
    PROMETHEUS_AVAILABLE = True
except ImportError:
    PROMETHEUS_AVAILABLE = False

# Custom registry for this engine
METRICS_REGISTRY = CollectorRegistry() if PROMETHEUS_AVAILABLE else None

# --- Prometheus Metrics ---
if PROMETHEUS_AVAILABLE:
    # Counters
    ORDERS_TOTAL = Counter(
        'execution_engine_orders_total',
        'Total orders placed',
        ['channel', 'venue', 'symbol', 'side', 'status'],
        registry=METRICS_REGISTRY
    )
    
    SIGNALS_PROCESSED = Counter(
        'execution_engine_signals_processed_total',
        'Total signals processed',
        ['signal_type', 'status'],
        registry=METRICS_REGISTRY
    )
    
    ERRORS_TOTAL = Counter(
        'execution_engine_errors_total',
        'Total errors',
        ['component', 'error_type'],
        registry=METRICS_REGISTRY
    )
    
    DRAWDOWN_HALTS = Counter(
        'execution_engine_drawdown_halts_total',
        'Total drawdown halts triggered',
        registry=METRICS_REGISTRY
    )
    
    # Gauges
    POSITION_NOTIONAL = Gauge(
        'execution_engine_position_notional',
        'Current position notional by channel',
        ['channel', 'venue', 'symbol'],
        registry=METRICS_REGISTRY
    )
    
    DAILY_PNL = Gauge(
        'execution_engine_daily_pnl',
        'Daily PnL in USD',
        ['channel'],
        registry=METRICS_REGISTRY
    )
    
    TOTAL_PNL = Gauge(
        'execution_engine_total_pnl',
        'Total PnL (realized + unrealized) in USD',
        registry=METRICS_REGISTRY
    )
    
    DRAWDOWN_PCT = Gauge(
        'execution_engine_drawdown_pct',
        'Current drawdown percentage',
        registry=METRICS_REGISTRY
    )
    
    STARTING_EQUITY = Gauge(
        'execution_engine_starting_equity',
        'Starting equity in USD',
        registry=METRICS_REGISTRY
    )
    
    OPEN_POSITIONS = Gauge(
        'execution_engine_open_positions',
        'Number of open positions',
        ['channel'],
        registry=METRICS_REGISTRY
    )
    
    CHANNEL_POSITIONS = Gauge(
        'execution_engine_channel_positions',
        'Number of positions per channel',
        ['channel'],
        registry=METRICS_REGISTRY
    )
    
    HEALTH_STATUS = Gauge(
        'execution_engine_health_status',
        'Health status: 1=healthy, 0=degraded, -1=offline',
        registry=METRICS_REGISTRY
    )
    
    CONSECUTIVE_FAILURES = Gauge(
        'execution_engine_consecutive_failures',
        'Consecutive failures count',
        registry=METRICS_REGISTRY
    )
    
    # Histograms
    ORDER_LATENCY = Histogram(
        'execution_engine_order_latency_seconds',
        'Order placement latency',
        ['venue', 'order_type'],
        registry=METRICS_REGISTRY
    )
    
    SIGNAL_PROCESSING_TIME = Histogram(
        'execution_engine_signal_processing_seconds',
        'Signal processing time',
        ['signal_type'],
        registry=METRICS_REGISTRY
    )


class HealthMonitor:
    """OpenAlice-compatible health monitor for execution engine.
    
    Mirrors BrokerHealthInfo from OpenAlice:
    - status: 'healthy' | 'degraded' | 'offline'
    - reach: 'down' | 'connected' | 'readable'
    - tier: 'data' | 'account' | 'trading'
    - consecutiveFailures, lastError, lastSuccessAt, lastFailureAt, recovering, disabled
    """
    
    def __init__(self, engine: ExecutionEngine):
        self.engine = engine
        self.consecutive_failures = 0
        self.last_error = None
        self.last_success_at = None
        self.last_failure_at = None
        self.recovering = False
        self.disabled = False
        self.tier = "trading"  # This engine places orders
        self._health_callbacks = []
    
    def add_callback(self, callback):
        """Add callback for health changes: callback(old_status, new_status)."""
        self._health_callbacks.append(callback)
    
    def _notify_health_change(self, old_status: str, new_status: str):
        for cb in self._health_callbacks:
            try:
                cb(old_status, new_status)
            except Exception:
                pass
    
    def record_success(self):
        """Record a successful operation."""
        old_failures = self.consecutive_failures
        self.consecutive_failures = 0
        self.last_success_at = datetime.now(timezone.utc).isoformat()
        self.recovering = False
        
        if PROMETHEUS_AVAILABLE:
            CONSECUTIVE_FAILURES.set(0)
            HEALTH_STATUS.set(1)
        
        if old_failures > 0:
            self._notify_health_change("degraded", "healthy")
    
    def record_failure(self, error: str):
        """Record a failed operation."""
        self.consecutive_failures += 1
        self.last_error = error
        self.last_failure_at = datetime.now(timezone.utc).isoformat()
        
        if PROMETHEUS_AVAILABLE:
            CONSECUTIVE_FAILURES.set(self.consecutive_failures)
        
        old_status = self.get_status()
        if self.consecutive_failures >= 5:
            self._notify_health_change(old_status, "offline")
            if PROMETHEUS_AVAILABLE:
                HEALTH_STATUS.set(-1)
        elif self.consecutive_failures >= 2:
            self._notify_health_change(old_status, "degraded")
            if PROMETHEUS_AVAILABLE:
                HEALTH_STATUS.set(0)
    
    def get_health(self) -> dict:
        """Get OpenAlice-compatible health info."""
        if self.disabled:
            status = "offline"
        elif self.consecutive_failures >= 5:
            status = "offline"
        elif self.consecutive_failures >= 2:
            status = "degraded"
        else:
            status = "healthy"
        
        # Determine reach based on exchange connectivity
        reach = "connected"
        if status == "offline":
            reach = "down"
        elif status == "degraded":
            reach = "connected"
        else:
            reach = "readable"
        
        return {
            "status": status,
            "reach": reach,
            "tier": self.tier,
            "consecutiveFailures": self.consecutive_failures,
            "lastError": self.last_error,
            "lastSuccessAt": self.last_success_at,
            "lastFailureAt": self.last_failure_at,
            "recovering": self.recovering,
            "disabled": self.disabled
        }
    
    def get_status(self) -> str:
        """Get current health status string."""
        if self.disabled or self.consecutive_failures >= 5:
            return "offline"
        elif self.consecutive_failures >= 2:
            return "degraded"
        return "healthy"
    
    def set_recovering(self, recovering: bool):
        """Set recovering state."""
        self.recovering = recovering
    
    def set_disabled(self, disabled: bool):
        """Disable/enable the engine."""
        old = self.get_status()
        self.disabled = disabled
        new = self.get_status()
        if old != new:
            self._notify_health_change(old, new)


class AutoRecovery:
    """Auto-recovery logic for execution engine."""
    
    def __init__(self, engine: ExecutionEngine, health_monitor: HealthMonitor):
        self.engine = engine
        self.health = health_monitor
        self.recovery_attempts = 0
        self.max_recovery_attempts = 3
        self.recovery_cooldown = 60  # seconds
        self.last_recovery_at = 0
    
    async def attempt_recovery(self) -> bool:
        """Attempt to recover from degraded/offline state."""
        now = time.time()
        if now - self.last_recovery_at < self.recovery_cooldown:
            return False
        
        if self.recovery_attempts >= self.max_recovery_attempts:
            return False
        
        self.recovery_attempts += 1
        self.last_recovery_at = now
        self.health.set_recovering(True)
        
        if self.engine.verbose:
            print(f"[recovery] Attempt {self.recovery_attempts}/{self.max_recovery_attempts}")
        
        try:
            # 1. Test exchange connectivity
            for venue in VENUES:
                ex = get_exch(venue, "spot")
                ex.fetch_ticker("BTC/USDT")
            
            # 2. Verify position tracking
            await self.engine.update_mark_to_market()
            
            # 3. Check risk state
            if self.engine.risk.check_drawdown_halt():
                if self.engine.verbose:
                    print("[recovery] Drawdown halt active, cannot recover")
                self.health.set_recovering(False)
                return False
            
            # Success
            self.health.record_success()
            self.recovery_attempts = 0
            self.health.set_recovering(False)
            if self.engine.verbose:
                print("[recovery] Recovery successful")
            return True
            self.health.set_recovering(False)
            
            if self.engine.verbose:
                print("[recovery] Recovery successful")
            return True
            
        except Exception as e:
            if self.engine.verbose:
                print(f"[recovery] Recovery failed: {e}")
            self.health.record_failure(f"Recovery failed: {e}")
            self.health.set_recovering(False)
            return False


class MetricsExporter:
    """Export Prometheus metrics and update gauges from engine state."""
    
    def __init__(self, engine: ExecutionEngine, health_monitor: HealthMonitor):
        self.engine = engine
        self.health = health_monitor
    
    def update_metrics(self):
        """Update all Prometheus gauges from current engine state."""
        if not PROMETHEUS_AVAILABLE:
            return
        
        # Update health
        health_info = self.health.get_health()
        status_map = {"healthy": 1, "degraded": 0, "offline": -1}
        HEALTH_STATUS.set(status_map.get(health_info["status"], -1))
        CONSECUTIVE_FAILURES.set(health_info["consecutiveFailures"])
        
        # Update PnL
        status = self.engine.get_status()
        DAILY_PNL.labels(channel="all").set(self.engine.risk.daily_pnl)
        TOTAL_PNL.set(status.get("total_pnl", 0))
        DRAWDOWN_PCT.set(status.get("drawdown_pct", 0))
        STARTING_EQUITY.set(self.engine.risk.starting_equity or 0)
        
        # Update channel positions
        for channel, count in self.engine.risk.channel_positions.items():
            CHANNEL_POSITIONS.labels(channel=channel).set(count)
        
        OPEN_POSITIONS.labels(channel="all").set(status.get("open_positions", 0))
        
        # Update per-channel PnL
        for channel, pnl in self.engine.risk.channel_pnl.items():
            DAILY_PNL.labels(channel=channel).set(pnl)
        
        # Update position notionals
        all_positions = self.engine.positions.get_all_positions()
        for key, pos in all_positions.items():
            if pos.get("qty", 0) != 0:
                venue = pos.get("venue", "")
                symbol = key.split("|")[1] if "|" in key else key
                channel = pos.get("channel", "unknown")
                notional = abs(pos["qty"] * pos.get("avg_price", 0))
                POSITION_NOTIONAL.labels(channel=channel, venue=venue, symbol=symbol).set(notional)
    
    def get_prometheus_output(self) -> bytes:
        """Get Prometheus metrics in text format."""
        if not PROMETHEUS_AVAILABLE:
            return b"# Prometheus client not installed\n"
        self.update_metrics()
        return generate_latest(METRICS_REGISTRY)
    
    def record_order(self, channel: str, venue: str, symbol: str, side: str, status: str):
        """Record order metrics."""
        if not PROMETHEUS_AVAILABLE:
            return
        ORDERS_TOTAL.labels(channel=channel, venue=venue, symbol=symbol, side=side, status=status).inc()
    
    def record_signal(self, signal_type: str, status: str):
        """Record signal processing metrics."""
        if not PROMETHEUS_AVAILABLE:
            return
        SIGNALS_PROCESSED.labels(signal_type=signal_type, status=status).inc()
    
    def record_error(self, component: str, error_type: str):
        """Record error metrics."""
        if not PROMETHEUS_AVAILABLE:
            return
        ERRORS_TOTAL.labels(component=component, error_type=error_type).inc()
    
    def record_drawdown_halt(self):
        """Record drawdown halt."""
        if not PROMETHEUS_AVAILABLE:
            return
        DRAWDOWN_HALTS.inc()


def create_health_endpoint(engine: ExecutionEngine) -> dict:
    """Create health endpoint response compatible with OpenAlice."""
    if not hasattr(engine, '_health_monitor'):
        engine._health_monitor = HealthMonitor(engine)
    if not hasattr(engine, '_auto_recovery'):
        engine._auto_recovery = AutoRecovery(engine, engine._health_monitor)
    if not hasattr(engine, '_metrics_exporter'):
        engine._metrics_exporter = MetricsExporter(engine, engine._health_monitor)
    
    health_info = engine._health_monitor.get_health()
    engine_status = engine.get_status()
    
    return {
        "engine": "execution_engine",
        "version": "1.0.0",
        "health": health_info,
        "status": engine_status,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


def create_metrics_endpoint(engine: ExecutionEngine) -> bytes:
    """Create Prometheus metrics endpoint."""
    if not hasattr(engine, '_metrics_exporter'):
        engine._metrics_exporter = MetricsExporter(engine, engine._health_monitor)
    return engine._metrics_exporter.get_prometheus_output()


# Monkey-patch ExecutionEngine with health/metrics methods
def _add_health_methods():
    def get_health(self):
        if not hasattr(self, '_health_monitor'):
            self._health_monitor = HealthMonitor(self)
            self._auto_recovery = AutoRecovery(self, self._health_monitor)
            self._metrics_exporter = MetricsExporter(self, self._health_monitor)
        return self._health_monitor.get_health()
    
    def get_prometheus_metrics(self):
        if not hasattr(self, '_metrics_exporter'):
            self._metrics_exporter = MetricsExporter(self, self._health_monitor)
        return self._metrics_exporter.get_prometheus_output()
    
    async def attempt_recovery(self):
        if not hasattr(self, '_auto_recovery'):
            self._auto_recovery = AutoRecovery(self, self._health_monitor)
        return await self._auto_recovery.attempt_recovery()
    
    def record_success(self):
        if not hasattr(self, '_health_monitor'):
            self._health_monitor = HealthMonitor(self)
        self._health_monitor.record_success()
    
    def record_failure(self, error: str):
        if not hasattr(self, '_health_monitor'):
            self._health_monitor = HealthMonitor(self)
        self._health_monitor.record_failure(error)
    
    ExecutionEngine.get_health = get_health
    ExecutionEngine.get_prometheus_metrics = get_prometheus_metrics
    ExecutionEngine.attempt_recovery = attempt_recovery
    ExecutionEngine.record_success = record_success
    ExecutionEngine.record_failure = record_failure


# ============================================================================
# PHASE 8: ML Signal Quality Filter Integration
# ============================================================================

try:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ml_infer import MLEntryFilter, ml_entry_signal
    import pandas as pd
    import numpy as np
    ML_AVAILABLE = True
except ImportError as e:
    ML_AVAILABLE = False
    _ML_IMPORT_ERROR = str(e)


class MLSignalFilter:
    """ML-based signal quality filter using trained entry probability model.
    
    Integrates with ExecutionEngine to score signals before execution.
    Uses MLEntryFilter from ml_infer.py with walk-forward trained model.
    Only applies to basis/funding channels where model features are relevant.
    """
    
    # Channels where ML model features are applicable
    ML_APPLICABLE_CHANNELS = {
        "funding_arb", "dated_basis", "xfund_live", "basis_dated_live"
    }
    
    def __init__(self, model_version: str = "latest", threshold: float = 0.6, enabled: bool = True, paper_mode: bool = True):
        self.model_version = model_version
        self.threshold = threshold
        self.enabled = enabled and ML_AVAILABLE
        self.paper_mode = paper_mode  # In paper mode, be permissive
        self._filter = None
        
        if self.enabled:
            try:
                self._filter = MLEntryFilter(model_version=model_version)
            except Exception as e:
                print(f"[ML Filter] Failed to load model: {e}")
                self.enabled = False
    
    def is_ready(self) -> bool:
        """Check if ML model is loaded and ready."""
        return self.enabled and self._filter is not None and self._filter.is_ready()
    
    def get_version(self) -> str:
        """Get ML model version."""
        if self._filter:
            return self._filter.get_version()
        return "unavailable"
    
    def _map_signal_to_ml_params(self, signal: str) -> dict | None:
        """Extract ML model parameters from signal for basis/funding channels."""
        import re
        
        # Parse signal for numeric values
        params = {
            "symbol": "BTC",
            "timeframe": "1h",
            "net_apy": 0.0,
            "funding_rate": 0.0,
            "basis": 0.0,
            "days_to_expiry": 90.0,
        }
        
        # Determine symbol
        if "ETH" in signal: params["symbol"] = "ETH"
        elif "SOL" in signal: params["symbol"] = "SOL"
        elif "BTC" in signal: params["symbol"] = "BTC"
        
        # Parse numeric values
        if "bp" in signal:
            match = re.search(r'([\d.]+)bp', signal)
            if match:
                params["funding_rate"] = float(match.group(1)) / 10000  # bp to decimal
        
        if "%/yr" in signal:
            match = re.search(r'([\d.]+)%/yr', signal)
            if match:
                params["net_apy"] = float(match.group(1)) / 100
        
        if "be" in signal and "d" in signal:
            match = re.search(r'be\s+([\d.]+)d', signal)
            if match:
                params["days_to_expiry"] = float(match.group(1))
        
        # For funding arb, basis is the annualized rate
        if "FUNDING-ARB" in signal:
            match = re.search(r'([\d.]+)%/yr', signal)
            if match:
                params["basis"] = float(match.group(1)) / 100
                params["net_apy"] = float(match.group(1)) / 100
        
        # For dated basis, basis is the annualized carry
        if "DATED-BASIS" in signal or "BASIS-DATED" in signal:
            match = re.search(r'([\d.]+)%/yr', signal)
            if match:
                params["basis"] = float(match.group(1)) / 100
                params["net_apy"] = float(match.group(1)) / 100
        
        return params
    
    def _get_signal_channel(self, signal: str) -> str:
        """Determine channel from signal prefix."""
        if signal.startswith("TRIANGULAR"): return "triangular"
        if signal.startswith("DEPEG"): return "depeg"
        if signal.startswith("XSPOT"): return "xspot"
        if signal.startswith("DATED-BASIS") or signal.startswith("BASIS-DATED"): return "dated_basis"
        if signal.startswith("FUNDING"): return "funding_arb"
        if signal.startswith("XFUND"): return "xfund_live"
        if signal.startswith("BASIS-DATED-LIVE"): return "basis_dated_live"
        if signal.startswith("GRADUATED"): return "graduated"
        return "unknown"
    
    def score_signal(self, signal: str) -> dict:
        """Score a signal with ML probability.
        
        Only applies to basis/funding channels. Other channels pass through.
        In paper_mode, always passes through regardless of ML score.
        
        Returns:
            dict with keys: prob, should_enter, version, features_built, error, channel
        """
        channel = self._get_signal_channel(signal)
        
        # Skip ML for non-applicable channels
        if channel not in self.ML_APPLICABLE_CHANNELS:
            return {
                "prob": 1.0,  # Pass through
                "should_enter": True,
                "version": "n/a",
                "features_built": False,
                "error": f"Channel {channel} not applicable for ML filtering",
                "channel": channel
            }
        
        if not self.is_ready():
            return {
                "prob": 1.0,  # Pass through if ML not ready
                "should_enter": True,
                "version": "unavailable",
                "features_built": False,
                "error": "ML model not loaded",
                "channel": channel
            }
        
        try:
            # Map signal to ML model parameters
            ml_params = self._map_signal_to_ml_params(signal)
            
            # Use convenience function from ml_infer
            result = ml_entry_signal(
                symbol=ml_params["symbol"],
                timeframe=ml_params["timeframe"],
                net_apy=ml_params["net_apy"],
                funding_rate=ml_params["funding_rate"],
                basis=ml_params["basis"],
                days_to_expiry=ml_params["days_to_expiry"],
                threshold=self.threshold,
                model_version=self.model_version
            )
            
            # In paper mode, be permissive - only block if very low confidence
            paper_threshold = 0.3 if self.paper_mode else self.threshold
            should_enter = result["ml_prob"] > paper_threshold
            
            return {
                "prob": result["ml_prob"],
                "should_enter": should_enter,
                "version": result["model_version"],
                "features_built": True,
                "error": None,
                "channel": channel,
                "ml_params": ml_params,
                "paper_mode": self.paper_mode,
                "effective_threshold": paper_threshold
            }
            
        except Exception as e:
            return {
                "prob": 1.0,  # Pass through on error
                "should_enter": True,
                "version": self.get_version(),
                "features_built": False,
                "error": str(e),
                "channel": channel
            }
    
    def filter_signals(self, signals: list[str]) -> list[dict]:
        """Filter a list of signals through ML quality filter.
        
        Returns list of {signal, ml_result, passed} dicts.
        """
        results = []
        for signal in signals:
            ml_result = self.score_signal(signal)
            passed = ml_result["should_enter"] or not self.enabled
            results.append({
                "signal": signal,
                "ml_result": ml_result,
                "passed": passed
            })
        return results


# Monkey-patch ExecutionEngine with ML filter
def _add_ml_methods():
    def init_ml_filter(self, model_version: str = "latest", threshold: float = 0.6, enabled: bool = True, paper_mode: bool = True):
        """Initialize ML signal filter."""
        if not hasattr(self, '_ml_filter'):
            self._ml_filter = MLSignalFilter(model_version, threshold, enabled, paper_mode)
    
    def filter_signals_ml(self, signals: list[str]) -> list[dict]:
        """Filter signals through ML quality filter."""
        if not hasattr(self, '_ml_filter'):
            self.init_ml_filter()
        return self._ml_filter.filter_signals(signals)
    
    def get_ml_filter_status(self) -> dict:
        """Get ML filter status."""
        if not hasattr(self, '_ml_filter'):
            return {"enabled": False, "ready": False, "error": "Not initialized"}
        return {
            "enabled": self._ml_filter.enabled,
            "ready": self._ml_filter.is_ready(),
            "version": self._ml_filter.get_version(),
            "threshold": self._ml_filter.threshold,
            "applicable_channels": list(self._ml_filter.ML_APPLICABLE_CHANNELS)
        }
    
    ExecutionEngine.init_ml_filter = init_ml_filter
    ExecutionEngine.filter_signals_ml = filter_signals_ml
    ExecutionEngine.get_ml_filter_status = get_ml_filter_status


# ============================================================================
# PHASE A2: Paper Hardening Integration
# ============================================================================

try:
    from paper_hardening import (
        SlippageModel, LatencySimulator, FailoverManager, 
        ReconciliationManager, TaxCalculator, PaperHardeningIntegrator
    )
    PAPER_HARDENING_AVAILABLE = True
except ImportError as e:
    PAPER_HARDENING_AVAILABLE = False
    _PAPER_HARDENING_ERROR = str(e)


def _add_paper_hardening_methods():
    """Add Phase A2 paper hardening methods to ExecutionEngine."""
    
    def init_paper_hardening(self, enable_slippage: bool = True, enable_latency: bool = True,
                            enable_failover: bool = True, enable_reconciliation: bool = True,
                            enable_tax: bool = True, paper_mode: bool = True):
        """Initialize Phase A2 paper hardening features."""
        if not PAPER_HARDENING_AVAILABLE:
            print(f"[warn] Paper hardening not available: {_PAPER_HARDENING_ERROR}")
            return
            
        if not hasattr(self, '_paper_hardening'):
            self._paper_hardening = PaperHardeningIntegrator(self)
            self._paper_hardening_config = {
                "enable_slippage": enable_slippage,
                "enable_latency": enable_latency,
                "enable_failover": enable_failover,
                "enable_reconciliation": enable_reconciliation,
                "enable_tax": enable_tax,
                "paper_mode": paper_mode
            }
            print(f"[exec] Paper hardening initialized (slippage={enable_slippage}, latency={enable_latency}, "
                  f"failover={enable_failover}, reconciliation={enable_reconciliation}, tax={enable_tax})")
    
    def get_slippage_estimate(self, venue: str, symbol: str, side: str, qty: float, 
                              price: float, channel: str) -> float:
        """Get estimated slippage for an order."""
        if not hasattr(self, '_paper_hardening'):
            return 0.0
        return self._paper_hardening.slippage_model.estimate_slippage(
            venue, symbol, side, qty, price, channel)
    
    def get_expected_fill_price(self, venue: str, symbol: str, side: str, 
                                qty: float, price: float, channel: str) -> float:
        """Get expected fill price including slippage."""
        if not hasattr(self, '_paper_hardening'):
            return price
        return self._paper_hardening.slippage_model.get_expected_fill_price(
            venue, symbol, side, qty, price, channel)
    
    def simulate_latency(self, venue: str) -> float:
        """Simulate order latency for a venue."""
        if not hasattr(self, '_paper_hardening'):
            return 0.0
        return self._paper_hardening.latency_sim.simulate_latency(venue)
    
    async def simulate_order_latency(self, venue: str):
        """Async sleep to simulate order latency."""
        if not hasattr(self, '_paper_hardening'):
            return
        await self._paper_hardening.latency_sim.simulate_order_latency(venue)
    
    def get_failover_status(self) -> dict:
        """Get failover manager status."""
        if not hasattr(self, '_paper_hardening'):
            return {"enabled": False}
        fm = self._paper_hardening.failover
        return {
            "enabled": True,
            "venue_failures": dict(fm.venue_failures),
            "circuit_open": dict(fm.venue_circuit_open),
            "healthy": {v: fm.is_venue_available(v) for v in VENUE_PRIORITY.keys()}
        }
    
    def record_venue_failure(self, venue: str, error: Exception):
        """Record a venue failure for failover tracking."""
        if hasattr(self, '_paper_hardening'):
            self._paper_hardening.failover.record_failure(venue, error)
    
    def record_venue_success(self, venue: str):
        """Record a venue success for failover tracking."""
        if hasattr(self, '_paper_hardening'):
            self._paper_hardening.failover.record_success(venue)
    
    def run_reconciliation(self, venues: list[str] = None) -> dict:
        """Run end-of-day position reconciliation."""
        if not hasattr(self, '_paper_hardening'):
            return {"enabled": False}
        if venues is None:
            venues = list(VENUE_PRIORITY.keys())
        return self._paper_hardening.run_reconciliation(venues)
    
    def get_reconciliation_status(self) -> dict:
        """Get reconciliation status."""
        if not hasattr(self, '_paper_hardening'):
            return {"enabled": False}
        return self._paper_hardening.reconciliation.get_drift_report()
    
    def get_tax_report(self) -> dict:
        """Get India tax report for filing."""
        if not hasattr(self, '_paper_hardening'):
            return {"enabled": False}
        return self._paper_hardening.get_tax_report()
    
    def process_trade_for_tax(self, side: str, qty: float, price_usd: float, 
                              timestamp: datetime = None) -> dict:
        """Process trade for India tax tracking."""
        if not hasattr(self, '_paper_hardening'):
            return {"enabled": False}
        if timestamp is None:
            timestamp = datetime.now(timezone.utc)
        return self._paper_hardening.process_trade_for_tax(side, qty, price_usd, timestamp)
    
    def update_slippage_depth(self, venue: str, symbol: str, bid_depth: float, 
                              ask_depth: float, spread_bps: float):
        """Update slippage model with current L2 depth data."""
        if hasattr(self, '_paper_hardening'):
            self._paper_hardening.slippage_model.update_depth(venue, symbol, bid_depth, ask_depth, 0)
    
    ExecutionEngine.init_paper_hardening = init_paper_hardening
    ExecutionEngine.get_slippage_estimate = get_slippage_estimate
    ExecutionEngine.get_expected_fill_price = get_expected_fill_price
    ExecutionEngine.simulate_latency = simulate_latency
    ExecutionEngine.simulate_order_latency = simulate_order_latency
    ExecutionEngine.get_failover_status = get_failover_status
    ExecutionEngine.record_venue_failure = record_venue_failure
    ExecutionEngine.record_venue_success = record_venue_success
    ExecutionEngine.run_reconciliation = run_reconciliation
    ExecutionEngine.get_reconciliation_status = get_reconciliation_status
    ExecutionEngine.get_tax_report = get_tax_report
    ExecutionEngine.process_trade_for_tax = process_trade_for_tax
    ExecutionEngine.update_slippage_depth = update_slippage_depth


_add_paper_hardening_methods()


# ============================================================================
# PHASE A3: ML Enhancements Integration
# ============================================================================

def _add_ml_enhancer_methods():
    """Add Phase A3 ML enhancer methods to ExecutionEngine."""
    
    def init_ml_enhancements(self, enable_regime: bool = True, enable_feature_expansion: bool = True,
                            enable_auto_retrain: bool = True, enable_monitoring: bool = True,
                            paper_mode: bool = True):
        """Initialize Phase A3 ML enhancements."""
        if not ML_ENHANCER_AVAILABLE:
            print(f"[warn] ML enhancer not available: {_ML_ENHANCER_ERROR}")
            return
            
        if not hasattr(self, '_ml_enhancer'):
            self._ml_enhancer = MLEnhancer(self)
            self._ml_enhancer.init_ml_enhancements(
                enable_regime=enable_regime,
                enable_feature_expansion=enable_feature_expansion,
                enable_auto_retrain=enable_auto_retrain,
                enable_monitoring=enable_monitoring,
                paper_mode=paper_mode
            )
            print(f"[exec] ML enhancements initialized (regime={enable_regime}, features={enable_feature_expansion}, "
                  f"retrain={enable_auto_retrain}, monitoring={enable_monitoring})")
    
    def get_current_regime(self, returns: pd.DataFrame = None) -> int:
        """Get current market regime."""
        if not hasattr(self, '_ml_enhancer'):
            return 2
        return self._ml_enhancer.get_current_regime(returns)
    
    def get_regime_info(self) -> dict:
        """Get current regime information."""
        if not hasattr(self, '_ml_enhancer'):
            return {"enabled": False}
        return self._ml_enhancer.get_regime_info()
    
    def expand_signal_features(self, signal: str, base_features: dict) -> dict:
        """Expand signal features with regime and cross-venue features."""
        if not hasattr(self, '_ml_enhancer'):
            return base_features
        return self._ml_enhancer.expand_signal_features(signal, base_features)
    
    def check_model_health(self) -> dict:
        """Check model health and drift."""
        if not hasattr(self, '_ml_enhancer'):
            return {"enabled": False}
        return self._ml_enhancer.check_model_health()
    
    def log_prediction(self, signal: str, prediction: float, true_label: float = None, 
                      features: dict = None, latency_ms: float = 0):
        """Log prediction for monitoring."""
        if not hasattr(self, '_ml_enhancer'):
            return
        self._ml_enhancer.log_prediction(signal, prediction, true_label, features, latency_ms)
    
    def trigger_retrain(self, labeled_df: pd.DataFrame = None) -> dict:
        """Manually trigger retraining."""
        if not hasattr(self, '_ml_enhancer'):
            return {"enabled": False}
        return self._ml_enhancer.trigger_retrain(labeled_df)
    
    def get_ml_status(self) -> dict:
        """Get comprehensive ML status."""
        if not hasattr(self, '_ml_enhancer'):
            return {"enabled": False}
        return self._ml_enhancer.get_ml_status()
    
    def get_ml_enhancer_status(self) -> dict:
        """Get ML enhancer status."""
        if not hasattr(self, '_ml_enhancer'):
            return {"enabled": False}
        return {
            "enabled": True,
            "config": self._ml_enhancer.ml_config,
            "current_regime": self._ml_enhancer.current_regime,
            "regime_name": self._ml_enhancer.regime_detector.get_regime_name(self._ml_enhancer.current_regime)
        }
    
    ExecutionEngine.init_ml_enhancements = init_ml_enhancements
    ExecutionEngine.get_current_regime = get_current_regime
    ExecutionEngine.get_regime_info = get_regime_info
    ExecutionEngine.expand_signal_features = expand_signal_features
    ExecutionEngine.check_model_health = check_model_health
    ExecutionEngine.log_prediction = log_prediction
    ExecutionEngine.trigger_retrain = trigger_retrain
    ExecutionEngine.get_ml_status = get_ml_status
    ExecutionEngine.get_ml_enhancer_status = get_ml_enhancer_status


_add_ml_enhancer_methods()


_add_ml_methods()

_add_health_methods()
