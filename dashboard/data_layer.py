"""Data layer for dashboard - reads state files, signal bus, gate."""
import json, time
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone

BASE = Path(__file__).resolve().parent.parent
STATE_DIR = BASE


def load_json(path: Path) -> Dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def load_bot_state(bot_name: str, timeframe: str = "1h") -> Dict:
    """Load bot state for a specific timeframe."""
    # Try timeframe-specific file first
    tf_file = STATE_DIR / f"{bot_name}_state_{timeframe}.json"
    if tf_file.exists():
        return load_json(tf_file)
    # Fallback to legacy file
    legacy_file = STATE_DIR / f"{bot_name}_state.json"
    return load_json(legacy_file)


def load_control_state(bot_name: str, timeframe: str = "1h") -> Dict:
    """Load control state for a specific timeframe."""
    tf_file = STATE_DIR / f"{bot_name}_control_{timeframe}.json"
    if tf_file.exists():
        return load_json(tf_file)
    legacy_file = STATE_DIR / f"{bot_name}_control.json"
    return load_json(legacy_file)


def get_all_bot_states() -> Dict[str, Dict]:
    """Get all bot states across all timeframes."""
    bots = {}
    for tf in ["1h", "4h", "12h"]:
        for bot in ["funding", "pairs", "xfund", "basis_dated"]:
            state = load_bot_state(bot, tf)
            if state:
                key = f"{bot}_{tf}"
                bots[key] = state
    # Also load legacy single-state bots
    for bot in ["basis", "vol"]:
        state = load_bot_state(bot)
        if state:
            bots[bot] = state
    return bots


def compute_bot_metrics(state: Dict) -> Dict:
    """Compute derived metrics from bot state."""
    closed = state.get("closed", [])
    positions = state.get("positions", {})
    equity = state.get("equity", 1000.0)
    pnl = equity - 1000.0
    
    # Win rate
    if closed:
        wins = sum(1 for t in closed if t.get("pnl", 0) > 0)
        win_rate = wins / len(closed)
    else:
        win_rate = None
    
    # Fee drag vs basis drag
    fees = sum(t.get("fees", 0) for t in closed)
    basis = sum(t.get("basis", 0) for t in closed)
    funding = sum(t.get("funding", t.get("collected", 0)) for t in closed)
    
    total_pnl_abs = sum(abs(t.get("pnl", 0)) for t in closed) if closed else 1
    fee_drag_pct = (fees / total_pnl_abs * 100) if total_pnl_abs > 0 else 0
    basis_drag_pct = (abs(basis) / total_pnl_abs * 100) if total_pnl_abs > 0 else 0
    
    return {
        "equity": equity,
        "pnl": pnl,
        "open_positions": len(positions),
        "closed_trades": len(closed),
        "scans": state.get("scans", 0),
        "win_rate": win_rate,
        "fee_drag_pct": fee_drag_pct,
        "basis_drag_pct": basis_drag_pct,
    }


def load_gate_state() -> Dict:
    """Load gate verdicts."""
    gate_file = STATE_DIR / "gate_state.json"
    return load_json(gate_file)


def load_signal_bus(signal_type: Optional[str] = None, limit: int = 100) -> List[Dict]:
    """Load recent signal bus messages."""
    signal_dir = BASE / "signals"
    if not signal_dir.exists():
        return []
    
    messages = []
    for f in sorted(signal_dir.glob("*.json"), reverse=True)[:limit * 2]:
        try:
            data = load_json(f)
            if signal_type and data.get("signal_type") != signal_type:
                continue
            messages.append(data)
            if len(messages) >= limit:
                break
        except Exception:
            pass
    return messages


def load_profit_monitor() -> Dict:
    """Load profit monitor state."""
    pm_file = STATE_DIR / "profit_state.json"
    return load_json(pm_file)


def load_watchdog_state() -> Dict:
    """Load watchdog state."""
    wd_file = STATE_DIR / "watchdog_state.json"
    return load_json(wd_file)


def get_fleet_summary() -> Dict:
    """Get overall fleet summary."""
    bot_states = get_all_bot_states()
    
    total_equity = sum(s.get("equity", 1000.0) for s in bot_states.values())
    total_pnl = sum(s.get("equity", 1000.0) - 1000.0 for s in bot_states.values())
    total_open = sum(len(s.get("positions", {})) for s in bot_states.values())
    total_closed = sum(len(s.get("closed", [])) for s in bot_states.values())
    
    gate = load_gate_state()
    verdicts = gate.get("verdicts", {})
    
    # Count healthy bots (has recent scan)
    now = time.time()
    healthy = 0
    total_bots = len(set(k.split("_")[0] for k in bot_states.keys()))
    for bot_name in ["funding", "pairs", "xfund", "basis_dated", "basis", "vol"]:
        for tf in ["1h", "4h", "12h"]:
            state = load_bot_state(bot_name, tf)
            if state and state.get("scans", 0) > 0:
                healthy += 1
                break
    
    return {
        "total_equity": round(total_equity, 2),
        "total_pnl": round(total_pnl, 2),
        "total_open_positions": total_open,
        "total_closed_trades": total_closed,
        "bots_healthy": healthy,
        "bots_total": total_bots,
        "gate_verdicts": verdicts,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def get_bot_detail(bot_name: str, timeframe: str = "1h") -> Optional[Dict]:
    """Get detailed state for a specific bot+timeframe."""
    state = load_bot_state(bot_name, timeframe)
    if not state:
        return None
    
    metrics = compute_bot_metrics(state)
    control = load_control_state(bot_name, timeframe)
    control_metrics = compute_bot_metrics(control) if control else None
    
    # Format closed trades for table
    closed = state.get("closed", [])
    trades = []
    for t in closed[-100:]:  # Last 100 trades
        trades.append({
            "sym": t.get("sym", t.get("pair", t.get("x", ""))),
            "venue": t.get("venue", "binance"),
            "pnl": round(t.get("pnl", 0), 4),
            "reason": t.get("reason", ""),
            "held_h": t.get("held_h", 0),
            "ts": t.get("ts", ""),
        })
    
    # Format open positions
    positions = []
    for sym, pos in state.get("positions", {}).items():
        positions.append({
            "sym": sym,
            "side": "short" if pos.get("sign", pos.get("sa", pos.get("hi", 1))) > 0 else "long",
            "entry_time": pos.get("t0", 0),
            "held_h": round((time.time() - pos.get("t0", time.time())) / 3600, 1),
        })
    
    return {
        "name": f"{bot_name}_{timeframe}",
        "metrics": metrics,
        "control_metrics": control_metrics,
        "trades": trades,
        "positions": positions,
    }


def get_gate_detail() -> Dict:
    """Get detailed gate state."""
    gate = load_gate_state()
    verdicts = gate.get("verdicts", {})
    ts = gate.get("ts", "")
    
    # Get bot states for gate
    bots = ["funding", "pairs", "xfund", "basis_dated", "basis", "vol"]
    detail = {}
    for bot in bots:
        state = load_bot_state(bot)
        closed = state.get("closed", [])
        pnls = [t.get("pnl", 0) for t in closed if isinstance(t.get("pnl"), (int, float))]
        
        control = load_control_state(bot)
        c_closed = control.get("closed", [])
        c_pnls = [t.get("pnl", 0) for t in c_closed if isinstance(t.get("pnl"), (int, float))]
        
        if pnls:
            import statistics
            mean_pnl = statistics.mean(pnls)
            # Bootstrap CI (simplified)
            ci_low = min(pnls) if len(pnls) > 1 else mean_pnl
            ci_high = max(pnls) if len(pnls) > 1 else mean_pnl
            sharpe = mean_pnl / statistics.stdev(pnls) if len(pnls) > 1 and statistics.stdev(pnls) > 0 else 0
        else:
            mean_pnl = ci_low = ci_high = sharpe = None
        
        control_mean = statistics.mean(c_pnls) if c_pnls else None
        control_n = len(c_pnls)
        
        detail[bot] = {
            "bot": bot,
            "verdict": verdicts.get(bot, "UNKNOWN"),
            "n": len(pnls),
            "mean_pnl": round(mean_pnl, 4) if mean_pnl else None,
            "ci_low": round(ci_low, 4) if ci_low else None,
            "ci_high": round(ci_high, 4) if ci_high else None,
            "sharpe": round(sharpe, 3) if sharpe else None,
            "dsr": 0.0,  # Simplified
            "control_mean": round(control_mean, 4) if control_mean else None,
            "control_n": control_n,
            "detail": f"n={len(pnls)}" + (f" mean${mean_pnl:+.4f}" if mean_pnl else "")
        }
    
    return {
        "verdicts": detail,
        "timestamp": ts,
    }