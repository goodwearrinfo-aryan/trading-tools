#!/usr/bin/env python3
"""edge-dashboard — FastAPI + Jinja2 web dashboard for edge-bots fleet. Paper, read-only.

Endpoints:
  /              - Main dashboard (HTML)
  /api/positions - All open positions across bots
  /api/pnl       - Realized P&L summary
  /api/gate      - Graduation gate verdicts
  /api/alerts    - Recent alerts (from profit_history.jsonl + gate_state.json)
  /ws            - WebSocket for live updates (pushes every scan cycle)
"""
import json, asyncio
from pathlib import Path
from datetime import datetime, timezone
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Edge Bots Dashboard")
templates = Jinja2Templates(directory=BASE / "templates")


# ── Connection manager for WebSocket ────────────────────────────────────────
class WSManager:
    def __init__(self):
        self.active = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


ws_mgr = WSManager()


# ── Data helpers ────────────────────────────────────────────────────────────
def load_state(name):
    p = BASE / name
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            return {}
    return {}


def get_positions():
    bots = [
        "funding", "basis", "vol", "pairs", "xfund", 
        "basis_dated", "term_structure"
    ]
    timeframes = ["1h", "4h", "12h", "30m"]
    out = {}
    for bot in bots:
        for tf in timeframes:
            fname = f"{bot}_state_{tf}.json"
            s = load_state(fname)
            pos = s.get("positions", {})
            if pos:
                key = f"{bot}:{tf}"
                out[key] = pos
    return out


def get_pnl_summary():
    bots = [
        "funding", "basis", "vol", "pairs", "xfund", 
        "basis_dated", "term_structure"
    ]
    timeframes = ["1h", "4h", "12h", "30m"]
    out = {}
    for bot in bots:
        for tf in timeframes:
            fname = f"{bot}_state_{tf}.json"
            s = load_state(fname)
            closed = s.get("closed", [])
            equity = s.get("equity", 1000)
            pnl = equity - 1000
            wins = sum(1 for t in closed if isinstance(t.get("pnl"), (int, float)) and t["pnl"] > 0)
            total = len([t for t in closed if isinstance(t.get("pnl"), (int, float))])
            wr = 100 * wins / total if total else 0
            key = f"{bot}:{tf}"
            out[key] = {"equity": equity, "pnl": pnl, "closed": total, "wins": wins, "wr": wr}
    return out


def get_gate():
    p = BASE / "gate_state.json"
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            return {}
    return {}


def get_recent_alerts(limit=20):
    alerts = []
    # From profit_history.jsonl
    ph = BASE / "profit_history.jsonl"
    if ph.exists():
        try:
            lines = ph.read_text().strip().split("\n")
            for line in lines[-limit:]:
                if line.strip():
                    alerts.append(json.loads(line))
        except Exception:
            pass
    # From gate_state.json verdicts
    gate = get_gate()
    if gate.get("verdicts"):
        for bot, verdict in gate["verdicts"].items():
            alerts.append({"ts": gate.get("ts"), "type": "gate", "bot": bot, "verdict": verdict})
    # Sort by timestamp descending
    alerts.sort(key=lambda x: x.get("ts", ""), reverse=True)
    return alerts[:limit]


# ── Periodic broadcast task ────────────────────────────────────────────────
async def periodic_broadcast():
    while True:
        await asyncio.sleep(30)  # push every 30s
        data = {
            "positions": get_positions(),
            "pnl": get_pnl_summary(),
            "gate": get_gate(),
            "alerts": get_recent_alerts(),
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        await ws_mgr.broadcast(data)


# ── Routes ──────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    asyncio.create_task(periodic_broadcast())


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {
        "request": request,
        "positions": get_positions(),
        "pnl": get_pnl_summary(),
        "gate": get_gate(),
        "alerts": get_recent_alerts(),
    })


@app.get("/api/positions")
async def api_positions():
    return get_positions()


@app.get("/api/pnl")
async def api_pnl():
    return get_pnl_summary()


@app.get("/api/gate")
async def api_gate():
    return get_gate()


@app.get("/api/alerts")
async def api_alerts():
    return get_recent_alerts()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws_mgr.connect(ws)
    try:
        while True:
            await ws.receive_text()  # keep alive
    except WebSocketDisconnect:
        ws_mgr.disconnect(ws)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)