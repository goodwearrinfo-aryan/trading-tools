#!/usr/bin/env python3
"""execution_engine — paper execution layer for profit_monitor signals.

Places orders via CCXT with idempotency keys, tracks positions/PnL,
enforces risk controls. Paper-only by default.
"""

import json, time, uuid, hashlib
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import ccxt

import edgelib as E
from profit_monitor import STATE, PERSIST_MIN, VENUES, NOTIONAL, MIN_DEPTH, MIN_ANN, MIN_BASIS_ANN, MIN_NET, MAX_HOLD_D, PERSIST_MIN_TF, UNIV, TRI_X, STABLES, VENUES, get_exch, perp, spot, book_depth, run_with_timeout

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


class PositionTracker:
    """Track positions and PnL across venues."""
    
    def __init__(self):
        self.state_file = E.BASE / "positions.json"
        self.positions = self._load()
    
    def _load(self):
        if Path(self.state_file).exists():
            return json.loads(Path(self.state_file).read_text())
        return {"positions": {}, "pnl_history": []}
    
    def _save(self):
        Path(self.state_file).write_text(json.dumps(self.positions, indent=2))
    
    def update(self, venue: str, symbol: str, side: str, qty: float, price: float, order_id: str):
        key = f"{venue}|{symbol}"
        if key not in self.positions["positions"]:
            self.positions["positions"][key] = {"qty": 0.0, "avg_price": 0.0, "side": "flat", "venue": "", "orders": []}
        
        pos = self.positions["positions"][key]
        pos["venue"] = venue
        
        if side == "buy":
            if pos["side"] in ("flat", "long"):
                new_qty = pos["qty"] + qty
                pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                pos["qty"] = new_qty
                pos["side"] = "long" if new_qty > 0 else "flat"
            else:  # short -> reduce or flip
                if qty >= pos["qty"]:
                    pos["qty"] = qty - pos["qty"]
                    pos["side"] = "long" if pos["qty"] > 0 else "flat"
                    pos["avg_price"] = price
                else:
                    pos["qty"] = pos["qty"] - qty
        else:  # sell
            if pos["side"] in ("flat", "short"):
                new_qty = pos["qty"] + qty
                pos["avg_price"] = (pos["avg_price"] * pos["qty"] + price * qty) / new_qty if new_qty > 0 else 0
                pos["qty"] = new_qty
                pos["side"] = "short" if new_qty > 0 else "flat"
            else:  # long -> reduce or flip
                if qty >= pos["qty"]:
                    pos["qty"] = qty - pos["qty"]
                    pos["side"] = "short" if pos["qty"] > 0 else "flat"
                    pos["avg_price"] = price
                else:
                    pos["qty"] = pos["qty"] - qty
        
        pos["orders"].append({"id": order_id, "side": side, "qty": qty, "price": price, "ts": datetime.now(timezone.utc).isoformat()})
        self._save()
    
    def get_position(self, venue: str, symbol: str):
        key = f"{venue}|{symbol}"
        return self.positions["positions"].get(key)
    
    def get_all_positions(self):
        return self.positions["positions"]


class RiskManager:
    """Risk controls: max position notional, max leverage, daily drawdown halt."""
    
    def __init__(self, max_position_notional=0, max_leverage=0, daily_drawdown_halt_pct=0):
        self.max_position_notional = max_position_notional
        self.max_leverage = max_leverage
        self.daily_drawdown_halt_pct = daily_drawdown_halt_pct
        self.starting_equity = None
        self.daily_pnl = 0.0
        self.day_start = datetime.now(timezone.utc).date()
    
    def _reset_daily(self):
        today = datetime.now(timezone.utc).date()
        if today != self.day_start:
            self.day_start = today
            self.daily_pnl = 0.0
    
    def set_starting_equity(self, equity: float):
        if self.starting_equity is None:
            self.starting_equity = equity
    
    def update_pnl(self, pnl_delta: float):
        self._reset_daily()
        self.daily_pnl += pnl_delta
    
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
    
    def _check_risk(self, venue: str, symbol: str, side: str, qty: float, price: float | None, notional: float) -> tuple[bool, str | None]:
        """Check all risk controls. Returns (allowed, error_msg)."""
        if self.risk.check_drawdown_halt():
            return False, "Daily drawdown halt triggered"
        
        # Check position notional
        current_pos = self.positions.get_position(venue, symbol)
        current_notional = 0.0
        if current_pos:
            current_notional = abs(current_pos["qty"] * (current_pos.get("avg_price", 0) or 0))
        
        order_notional = self._estimate_notional(symbol, qty, None)
        new_notional = current_notional + order_notional
        if not self.risk.check_position_notional(new_notional):
            return False, f"Max position notional exceeded: {new_notional:.0f} > {self.max_position_notional}"
        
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
        notional = self._estimate_notional(symbol, qty, None)
        allowed, err = self._check_risk(venue, symbol, "buy" if side == "buy" else "sell", qty, None, notional)
        if not allowed:
            if self.verbose:
                print(f"  [exec] Risk check failed: {err}")
            return {"error": err}
        
        # Get exchange client
        try:
            exchange = get_exch(venue)
        except Exception as e:
            return {"error": f"Failed to get exchange {venue}: {e}"}
        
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
            self.positions.update(venue, symbol, "buy" if side == "buy" else "sell", filled_qty, fill_price, order_id)
            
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
            exchange = get_exch(venue)
            result = exchange.cancel_order(order_id, symbol)
            return {"success": True, "result": result}
        except Exception as e:
            return {"error": str(e)}
    
    def cancel_all_orders(self, venue: str, symbol: str) -> dict:
        try:
            exchange = get_exch(venue)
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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        # Load starting equity from first account
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        """Initialize starting equity from first available account."""
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        """Process confirmed signals from profit_monitor and execute orders."""
        results = []
        
        for signal in signals:
            # Parse signal description to extract trade details
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        """Execute funding arb: short high funding venue, long low funding venue."""
        # Parse: "FUNDING-ARB BTC 25.5%/yr short binance/long bybit (be 2.1d, $50k)"
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        # Get current funding rates and verify opportunity still exists
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            # Get current funding rates
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            # Check if opportunity still exists
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            # Check depth
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            # Calculate position size (use NOTIONAL / price)
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            # Size position to NOTIONAL
            qty = NOTIONAL / ((price_hi + price_lo) / 2)
            
            # Place orders: short on high funding venue, long on low funding venue
            results = []
            
            # Short on high funding venue
            result_short = self._place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            # Long on low funding venue
            result_long = self._place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _place_order(self, channel: str, venue: str, symbol: str, side: str, qty: float, 
                     order_type: str = "market", price: float | None = None) -> dict:
        """Place a single order with risk checks."""
        return self.executor.place_order("funding_arb", venue, symbol, side, qty, "market", None, False, None)
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        # Load starting equity from first account
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        """Initialize starting equity from first available account."""
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        """Process confirmed signals from profit_monitor and execute orders."""
        results = []
        
        for signal in signals:
            # Parse signal description to extract trade details
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        """Execute funding arb: short high funding venue, long low funding venue."""
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        # Get current funding rates and verify opportunity still exists
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            # Get current funding rates
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            # Check if opportunity still exists
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            # Check depth
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            # Calculate position size
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            # Size position to NOTIONAL
            avg_price = (price_hi + price_lo) / 2
            qty = NOTIONAL / avg_price
            
            # Place orders: short on high funding venue, long on low funding venue
            results = []
            
            # Short on high funding venue
            result_short = self.executor.place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            # Long on low funding venue
            result_long = self.executor.place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        # Load starting equity from first account
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        """Initialize starting equity from first available account."""
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        """Process confirmed signals from profit_monitor and execute orders."""
        results = []
        
        for signal in signals:
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            avg_price = (price_hi + price_lo) / 2
            qty = NOTIONAL / avg_price
            
            results = []
            result_short = self.executor.place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            result_long = self.executor.place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        results = []
        
        for signal in signals:
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            avg_price = (price_hi + price_lo) / 2
            qty = NOTIONAL / avg_price
            
            results = []
            result_short = self.executor.place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            result_long = self.executor.place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        results = []
        
        for signal in signals:
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            avg_price = (price_hi + price_lo) / 2
            qty = NOTIONAL / avg_price
            
            results = []
            result_short = self.executor.place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            result_long = self.executor.place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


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
        self.executor = OrderExecutor(self.risk, self, verbose=verbose)
        self.verbose = verbose
        
        self._init_starting_equity()
    
    def _init_starting_equity(self):
        try:
            for venue in VENUES:
                ex = get_exch(venue)
                bal = ex.fetch_balance()
                total = float(bal.get("total", {}).get("USDT", 0))
                if total > 0:
                    self.risk.set_starting_equity(total)
                    if self.verbose:
                        print(f"[exec] Starting equity set from {venue}: ${total:,.2f}")
                    break
        except Exception:
            pass
    
    def process_signals(self, signals: list[dict]) -> list[dict]:
        results = []
        
        for signal in signals:
            if "FUNDING-ARB" in signal:
                result = self._execute_funding_arb(signal)
            elif "TRIANGULAR" in signal:
                result = self._execute_triangular(signal)
            elif "DEPEG" in signal:
                result = self._execute_depeg(signal)
            elif "XSPOT" in signal:
                result = self._execute_xspot(signal)
            elif "DATED-BASIS" in signal or "BASIS-DATED" in signal:
                result = self._execute_dated_basis(signal)
            elif "XFUND-LIVE" in signal:
                result = self._execute_xfund_live(signal)
            elif "BASIS-DATED-LIVE" in signal:
                result = self._execute_basis_dated_live(signal)
            elif "GRADUATED" in signal:
                result = {"info": "Graduated bot signal - no auto-execution"}
            else:
                result = {"info": f"Unknown signal type: {signal[:50]}"}
            
            results.append({"signal": signal, "result": result})
        
        return results
    
    def _execute_funding_arb(self, signal: str) -> dict:
        import re
        match = re.search(r'FUNDING-ARB\s+(\w+)\s+[\d.]+%\S*\s+short\s+(\w+)/long\s+(\w+)', signal)
        if not match:
            return {"action": "funding_arb", "status": "parse_failed", "signal": signal[:100]}
        
        symbol, venue_short, venue_long = match.groups()
        if self.verbose:
            print(f"[exec] Executing funding arb: {symbol} short {venue_short} / long {venue_long}")
        
        ex_hi = get_exch(venue_short)
        ex_lo = get_exch(venue_long)
        symbol_perp = perp(symbol)
        
        try:
            fr_hi = ex_hi.fetch_funding_rate(symbol_perp)
            fr_lo = ex_lo.fetch_funding_rate(symbol_perp)
            rate_hi = fr_hi.get("fundingRate", 0)
            rate_lo = fr_lo.get("fundingRate", 0)
            
            if rate_hi is None or rate_lo is None:
                return {"action": "funding_arb", "status": "no_funding_data", "symbol": symbol}
            
            ann = (rate_hi - rate_lo) * 3 * 365
            if ann <= MIN_ANN:
                return {"action": "funding_arb", "status": "opportunity_gone", "annualized": ann}
            
            sym = perp(symbol)
            dep = min(book_depth(get_exch(venue_short), sym), book_depth(get_exch(venue_long), sym))
            if dep < MIN_DEPTH:
                return {"action": "funding_arb", "status": "insufficient_depth", "depth": dep}
            
            ticker_hi = get_exch(venue_short).fetch_ticker(perp(symbol))
            ticker_lo = get_exch(venue_long).fetch_ticker(perp(symbol))
            price_hi = ticker_hi.get("last", 0)
            price_lo = ticker_lo.get("last", 0)
            
            if price_hi <= 0 or price_lo <= 0:
                return {"action": "funding_arb", "status": "no_price_data"}
            
            avg_price = (price_hi + price_lo) / 2
            qty = NOTIONAL / avg_price
            
            results = []
            result_short = self.executor.place_order("funding_arb", venue_short, perp(symbol), "sell", qty)
            results.append(("short", venue_short, result_short))
            
            result_long = self.executor.place_order("funding_arb", venue_long, perp(symbol), "buy", qty)
            results.append(("long", venue_long, result_long))
            
            return {"action": "funding_arb", "symbol": symbol, "short_venue": venue_short, "long_venue": venue_long, "results": results}
        
        except Exception as e:
            return {"action": "funding_arb", "status": "error", "error": str(e)}
    
    def _execute_triangular(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute triangular: {signal[:80]}")
        return {"action": "triangular", "status": "placeholder"}
    
    def _execute_depeg(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute depeg: {signal[:80]}")
        return {"action": "depeg", "status": "placeholder"}
    
    def _execute_xspot(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xspot: {signal[:80]}")
        return {"action": "xspot", "status": "placeholder"}
    
    def _execute_dated_basis(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute dated basis: {signal[:80]}")
        return {"action": "dated_basis", "status": "placeholder"}
    
    def _execute_xfund_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute xfund live: {signal[:80]}")
        return {"action": "xfund_live", "status": "placeholder"}
    
    def _execute_basis_dated_live(self, signal: str) -> dict:
        if self.verbose:
            print(f"[exec] Would execute basis dated live: {signal[:80]}")
        return {"action": "basis_dated_live", "status": "placeholder"}


def run_with_timeout(func, timeout_sec, *args, **kwargs):
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(func, *args, **kwargs)
        try:
            return future.result(timeout=timeout_sec)
        except FuturesTimeoutError:
            return []


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Execution Engine for Edge Bots")
    parser.add_argument("--stats", action="store_true", help="Show execution engine status")
    parser.add_argument("--risk-notional", type=float, default=0, help="Max position notional (USD)")
    parser.add_argument("--risk-leverage", type=float, default=0, help="Max leverage")
    parser.add_argument("--risk-drawdown", type=float, default=0, help="Daily drawdown halt percent")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    args = parser.parse_args()
    
    risk_config = {}
    if args.risk_notional > 0:
        risk_config["max_position_notional"] = args.risk_notional
    if args.risk_leverage > 0:
        risk_config["max_leverage"] = args.risk_leverage
    if args.risk_drawdown > 0:
        risk_config["daily_drawdown_halt_pct"] = args.risk_drawdown
    
    if args.stats:
        run_execution_engine(risk_config=risk_config if risk_config else None, stats_only=True)
    else:
        run_execution_engine(risk_config=risk_config if risk_config else None, verbose=args.verbose)

def run_execution_engine(risk_config: dict = None, verbose=False, stats_only=False):
    """Run the execution engine - load state and process any pending signals."""
    engine = ExecutionEngine(risk_config, verbose=verbose)
    
    # Load profit_monitor state
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    signals = state.get("signals", [])
    
    if stats_only:
        print("=== Execution Engine Status ===")
        print(f"Risk Config: {json.dumps({'max_position_notional': engine.risk.max_position_notional, 'max_leverage': engine.risk.max_leverage, 'daily_drawdown_halt_pct': engine.risk.daily_drawdown_halt_pct}, indent=2)}")
        print(f"Starting Equity: {engine.risk.starting_equity}")
        print(f"Daily PnL: {engine.risk.daily_pnl}")
        print(f"Positions: {len(engine.positions.get_all_positions())}")
        for k, v in engine.positions.get_all_positions().items():
            print(f"  {k}: {v['side']} {v['qty']} @ {v['avg_price']}")
        return
    
    # Get confirmed signals (persisted >= PERSIST_MIN or graduated)
    # This is a simplified version - in production we'd track persistence properly
    print(f"[exec] Would process {len(signals)} signals")
    if verbose:
        print("[exec] Running in verbose mode - no orders placed (placeholder mode)")
    
    return {"processed": len(signals), "executed": 0, "note": "Placeholder mode - no actual orders placed"}


def run_with_timeout(func, timeout_sec, *args, **kwargs):
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(func, *args, **kwargs)
        try:
            return future.result(timeout=timeout_sec)
        except FuturesTimeoutError:
            return []


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Execution Engine for Edge Bots")
    parser.add_argument("--stats", action="store_true", help="Show execution engine status")
    parser.add_argument("--risk-notional", type=float, default=0, help="Max position notional (USD)")
    parser.add_argument("--risk-leverage", type=float, default=0, help="Max leverage")
    parser.add_argument("--risk-drawdown", type=float, default=0, help="Daily drawdown halt percent")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    args = parser.parse_args()
    
    risk_config = {}
    if args.risk_notional > 0:
        risk_config["max_position_notional"] = args.risk_notional
    if args.risk_leverage > 0:
        risk_config["max_leverage"] = args.risk_leverage
    if args.risk_drawdown > 0:
        risk_config["daily_drawdown_halt_pct"] = args.risk_drawdown
    
    if args.stats:
        run_execution_engine(risk_config=risk_config if risk_config else None, stats_only=True)
    else:
        run_execution_engine(risk_config=risk_config if risk_config else None, verbose=args.verbose)