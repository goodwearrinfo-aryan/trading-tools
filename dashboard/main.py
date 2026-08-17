"""FastAPI dashboard backend for edge-bots fleet — serves API + static HTML frontend."""
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import json, time
from pathlib import Path

from .models import FleetSummary, BotState, GateVerdict, SignalBusMessage, ProfitMonitorState
from .data_layer import (
    get_fleet_summary, get_all_bot_states, load_bot_state, load_control_state,
    compute_bot_metrics, load_gate_state, load_signal_bus, load_profit_monitor,
    load_watchdog_state, get_bot_detail, get_gate_detail
)

app = FastAPI(title="Edge-Bots Dashboard", version="1.0.0")

# CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static files
STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

BASE = Path(__file__).resolve().parent.parent


@app.get("/")
async def root():
    """Serve the HTML dashboard."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/fleet/summary", response_model=FleetSummary)
async def fleet_summary():
    """Overall fleet health summary."""
    return get_fleet_summary()


@app.get("/api/bots", response_model=Dict[str, Any])
async def list_bots():
    """List all bots with their states across timeframes."""
    bot_states = get_all_bot_states()
    result = {}
    for key, state in bot_states.items():
        parts = key.split("_")
        bot = parts[0]
        tf = parts[1] if len(parts) > 1 else "1h"
        metrics = compute_bot_metrics(state)
        result[key] = {
            "bot": bot,
            "timeframe": tf,
            **metrics,
        }
    return result


@app.get("/api/bots/{bot_name}", response_model=Dict[str, Any])
async def get_bot(bot_name: str, timeframe: str = Query("1h", regex="^(1h|4h|12h)$")):
    """Get detailed state for a specific bot+timeframe."""
    detail = get_bot_detail(bot_name, timeframe)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Bot {bot_name} ({timeframe}) not found")
    return detail


@app.get("/api/bots/{bot_name}/pnl", response_model=Dict[str, Any])
async def get_bot_pnl(bot_name: str, timeframe: str = Query("1h", regex="^(1h|4h|12h)$")):
    """Get P&L breakdown for a bot."""
    state = load_bot_state(bot_name, timeframe)
    if not state:
        raise HTTPException(status_code=404, detail=f"Bot {bot_name} ({timeframe}) not found")
    
    closed = state.get("closed", [])
    positions = state.get("positions", {})
    
    total_fees = sum(t.get("fees", 0) for t in closed)
    total_basis = sum(t.get("basis", 0) for t in closed)
    total_funding = sum(t.get("funding", t.get("collected", 0)) for t in closed)
    total_pnl = sum(t.get("pnl", 0) for t in closed)
    
    by_reason = {}
    for t in closed:
        reason = t.get("reason", "unknown")
        if reason not in by_reason:
            by_reason[reason] = {"count": 0, "pnl": 0, "fees": 0, "basis": 0, "funding": 0}
        by_reason[reason]["count"] += 1
        by_reason[reason]["pnl"] += t.get("pnl", 0)
        by_reason[reason]["fees"] += t.get("fees", 0)
        by_reason[reason]["basis"] += t.get("basis", 0)
        by_reason[reason]["funding"] += t.get("funding", t.get("collected", 0))
    
    by_tf = {}
    for tf in ["1h", "4h", "12h"]:
        tf_state = load_bot_state(bot_name, tf)
        tf_closed = tf_state.get("closed", [])
        if tf_closed:
            by_tf[tf] = {
                "trades": len(tf_closed),
                "pnl": sum(t.get("pnl", 0) for t in tf_closed),
                "win_rate": sum(1 for t in tf_closed if t.get("pnl", 0) > 0) / len(tf_closed),
            }
    
    return {
        "bot": bot_name,
        "timeframe": timeframe,
        "total_pnl": round(total_pnl, 4),
        "total_fees": round(total_fees, 4),
        "total_basis": round(total_basis, 4),
        "total_funding": round(total_funding, 4),
        "closed_trades": len(closed),
        "open_positions": len(positions),
        "by_reason": by_reason,
        "by_timeframe": by_tf,
    }


@app.get("/api/bots/{bot_name}/trades", response_model=List[Dict[str, Any]])
async def get_bot_trades(
    bot_name: str, 
    timeframe: str = Query("1h", regex="^(1h|4h|12h)$"),
    limit: int = Query(100, ge=1, le=1000),
    reason: Optional[str] = None
):
    """Get paginated closed trades for a bot."""
    state = load_bot_state(bot_name, timeframe)
    if not state:
        raise HTTPException(status_code=404, detail=f"Bot {bot_name} ({timeframe}) not found")
    
    closed = state.get("closed", [])
    if reason:
        closed = [t for t in closed if t.get("reason") == reason]
    
    trades = []
    for t in closed[-limit:]:
        trades.append({
            "sym": t.get("sym", t.get("pair", t.get("x", ""))),
            "venue": t.get("venue", "binance"),
            "pnl": round(t.get("pnl", 0), 4),
            "reason": t.get("reason", ""),
            "held_h": t.get("held_h", 0),
            "ts": t.get("ts", ""),
            "fees": round(t.get("fees", 0), 4),
            "basis": round(t.get("basis", 0), 4),
            "funding": round(t.get("funding", t.get("collected", 0)), 4),
        })
    return trades


@app.get("/api/gate", response_model=Dict[str, Any])
async def get_gate():
    """Get current gate verdicts with detail."""
    return get_gate_detail()


@app.get("/api/gate/history", response_model=List[Dict[str, Any]])
async def get_gate_history(limit: int = 50):
    """Get gate verdict history from vault."""
    vault_file = Path.home() / "Documents/PolymarketVault/Reports/edge_bots_gate.md"
    if not vault_file.exists():
        return []
    return []


@app.get("/api/signals", response_model=List[SignalBusMessage])
async def get_signals(
    signal_type: Optional[str] = None,
    symbol: Optional[str] = None,
    venue: Optional[str] = None,
    timeframe: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500)
):
    """Get recent signal bus messages with filters."""
    signals = load_signal_bus(signal_type, limit)
    
    filtered = []
    for s in signals:
        if symbol and s.get("payload", {}).get("sym") != symbol:
            continue
        if venue and s.get("venue") not in (venue, "all"):
            continue
        if timeframe and s.get("timeframe") != timeframe:
            continue
        filtered.append(s)
        if len(filtered) >= limit:
            break
    return filtered


@app.get("/api/signals/stats", response_model=Dict[str, Any])
async def get_signal_stats():
    """Get signal bus statistics."""
    signals = load_signal_bus(limit=1000)
    
    by_type = {}
    by_source = {}
    by_venue = {}
    for s in signals:
        st = s.get("signal_type", "unknown")
        src = s.get("source", "unknown")
        v = s.get("venue", "unknown")
        by_type[st] = by_type.get(st, 0) + 1
        by_source[src] = by_source.get(src, 0) + 1
        by_venue[v] = by_venue.get(v, 0) + 1
    
    now = time.time()
    recent = [s for s in signals if now - s.get("timestamp", 0) < 3600]
    rate_per_min = len(recent) / 60
    
    signal_dir = BASE / "signals"
    disk_mb = 0
    if signal_dir.exists():
        for f in signal_dir.glob("*.json"):
            disk_mb += f.stat().st_size
        disk_mb /= 1024 * 1024
    
    return {
        "total_messages": len(signals),
        "by_type": by_type,
        "by_source": by_source,
        "by_venue": by_venue,
        "rate_per_min": round(rate_per_min, 2),
        "disk_mb": round(disk_mb, 2),
    }


@app.get("/api/controls/{bot_name}", response_model=Dict[str, Any])
async def get_control(bot_name: str, timeframe: str = Query("1h", regex="^(1h|4h|12h)$")):
    """Get control twin state for a bot."""
    control = load_control_state(bot_name, timeframe)
    if not control:
        raise HTTPException(status_code=404, detail=f"Control {bot_name} ({timeframe}) not found")
    
    metrics = compute_bot_metrics(control)
    
    closed = control.get("closed", [])
    pnls = [t.get("pnl", 0) for t in closed]
    
    return {
        "bot": f"{bot_name}_control",
        "timeframe": timeframe,
        "metrics": metrics,
        "pnl_distribution": {
            "min": min(pnls) if pnls else 0,
            "max": max(pnls) if pnls else 0,
            "mean": sum(pnls) / len(pnls) if pnls else 0,
            "count": len(pnls),
        },
    }


@app.get("/api/profit", response_model=Dict[str, Any])
async def get_profit_monitor():
    """Get profit monitor state."""
    return load_profit_monitor()


@app.get("/api/watchdog", response_model=Dict[str, Any])
async def get_watchdog():
    """Get watchdog state."""
    return load_watchdog_state()


@app.get("/api/health", response_model=Dict[str, Any])
async def health_check():
    """Health check endpoint."""
    wd = load_watchdog_state()
    problems = wd.get("problems", [])
    return {
        "status": "healthy" if not problems else "degraded",
        "problems": problems,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# WebSocket for live updates
from fastapi import WebSocket, WebSocketDisconnect
from typing import Set

active_connections: Set[WebSocket] = set()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_connections.add(websocket)
    try:
        while True:
            summary = get_fleet_summary()
            await websocket.send_json(summary)
            await asyncio.sleep(5)
    except WebSocketDisconnect:
        active_connections.remove(websocket)
    except Exception:
        active_connections.discard(websocket)


import asyncio


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8081, log_level="info")