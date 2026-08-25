"""FastAPI dashboard backend for edge-bots fleet — serves API + static HTML frontend."""
from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import json, time, asyncio, os
from pathlib import Path
from collections import defaultdict

from .models import FleetSummary, BotState, GateVerdict, SignalBusMessage, ProfitMonitorState
from .data_layer import (
    get_fleet_summary, get_all_bot_states, load_bot_state, load_control_state,
    compute_bot_metrics, load_gate_state, load_signal_bus, load_profit_monitor,
    load_watchdog_state, get_bot_detail, get_gate_detail
)
from .pages.execution_engine_page import router as execution_router

app = FastAPI(title="Edge-Bots Dashboard", version="1.0.0")

# Include execution engine router
app.include_router(execution_router)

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


# ============================================================================
# PHASE A4: Alerting System
# ============================================================================

class AlertManager:
    """Centralized alerting with multiple channels (iMessage, Slack, Webhook)."""
    
    def __init__(self):
        self.channels = {}
        self.rate_limits = defaultdict(list)
        self.dedupe_cache = {}
        self.max_dedupe_age = 300  # 5 minutes
    
    def register_channel(self, name: str, sender):
        """Register an alert channel (imessage, slack, webhook)."""
        self.channels[name] = sender
    
    def _check_rate_limit(self, channel: str) -> bool:
        now = time.time()
        self.rate_limits[channel] = [t for t in self.rate_limits[channel] if now - t < 60]
        if len(self.rate_limits[channel]) >= 10:  # Max 10/min
            return False
        self.rate_limits[channel].append(now)
        return True
    
    def _check_dedupe(self, key: str) -> bool:
        now = time.time()
        if key in self.dedupe_cache:
            if now - self.dedupe_cache[key] < self.max_dedupe_age:
                return False
        self.dedupe_cache[key] = now
        return True
    
    async def send_alert(self, level: str, title: str, message: str, channels: List[str] = None):
        """Send alert to specified channels (or all if None)."""
        channels = channels or list(self.channels.keys())
        dedupe_key = f"{level}:{title}"
        
        if not self._check_dedupe(dedupe_key):
            return {"status": "deduped"}
        
        results = {}
        for channel in channels:
            if channel not in self.channels:
                results[channel] = {"status": "unknown_channel"}
                continue
            
            if not self._check_rate_limit(channel):
                results[channel] = {"status": "rate_limited"}
                continue
            
            try:
                await self.channels[channel](level, title, message)
                results[channel] = {"status": "sent"}
            except Exception as e:
                results[channel] = {"status": "error", "error": str(e)}
        
        return {"status": "completed", "results": results}


# Global alert manager
alert_manager = AlertManager()


# iMessage channel (via BlueBubbles)
async def imessage_sender(level: str, title: str, message: str):
    """Send iMessage via BlueBubbles API."""
    import httpx
    url = "http://localhost:8080/api/v1/message"  # BlueBubbles default
    payload = {
        "recipient": os.getenv("IMESSAGE_RECIPIENT", ""),
        "message": f"[{level}] {title}\n{message}"
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(url, json=payload)


# Slack webhook
async def slack_sender(level: str, title: str, message: str):
    """Send alert to Slack via webhook."""
    import httpx
    webhook_url = os.getenv("SLACK_WEBHOOK_URL", "")
    if not webhook_url:
        return
    
    color = {"INFO": "#3b82f6", "WARN": "#f59e0b", "CRITICAL": "#ef4444"}.get(level, "#3b82f6")
    payload = {
        "attachments": [{
            "color": color,
            "title": f"[{level}] {title}",
            "text": message,
            "ts": int(time.time())
        }]
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(webhook_url, json=payload)


# Generic webhook
async def webhook_sender(level: str, title: str, message: str):
    """Send alert to generic webhook."""
    import httpx
    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "")
    if not webhook_url:
        return
    
    payload = {
        "level": level,
        "title": title,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(webhook_url, json=payload)


# Register default channels
alert_manager.register_channel("imessage", imessage_sender)
alert_manager.register_channel("slack", slack_sender)
alert_manager.register_channel("webhook", webhook_sender)


# ============================================================================
# PHASE A4: Health Timeline API
# ============================================================================

@app.get("/api/execution/health/timeline")
async def get_health_timeline(limit: int = 100):
    """Get health status timeline for the execution engine."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        
        # This would ideally come from a persisted timeline
        # For now, return current health + mock history
        health = engine.get_health()
        status = engine.get_status()
        
        return {
            "current": health,
            "status": status,
            "history": [
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "health": health,
                    "status": status
                }
            ][:limit]
        }
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/alerts/test")
async def test_alert(level: str = "INFO", title: str = "Test Alert", message: str = "This is a test alert", channels: List[str] = None):
    """Test alert endpoint."""
    return await alert_manager.send_alert(level, title, message, channels)


@app.get("/api/alerts/channels")
async def list_alert_channels():
    """List available alert channels."""
    return {"channels": list(alert_manager.channels.keys())}


# ============================================================================
# PHASE A4: WebSocket with Reconnection Support
# ============================================================================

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


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8081, log_level="info")