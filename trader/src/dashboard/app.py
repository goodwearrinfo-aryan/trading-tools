"""FastAPI dashboard — live portfolio state + recent signals/fills.

Reads from a shared `DashboardState` object that the main loop mutates.
Read-only from the API's perspective; the loop is the sole writer.

Endpoints:
  GET /               — single-page HTML
  GET /api/health     — liveness probe (used by Docker healthcheck)
  GET /api/state      — current portfolio snapshot
  GET /api/orders     — recent fills from journal
  GET /api/signals    — recent signals from journal
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

if TYPE_CHECKING:
    from src.journal.db import Journal


@dataclass
class DashboardState:
    """Shared mutable state between the trading loop and the API."""
    mode: str = "paper"
    pairs: list[str] = field(default_factory=list)
    equity: float = 0.0
    cash: float = 0.0
    positions_value: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    drawdown: float = 0.0
    last_update: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def create_app(
    state: DashboardState | None = None,
    journal: "Journal | None" = None,
) -> FastAPI:
    """Build the FastAPI app. State and journal are injected."""
    app = FastAPI(title="Crypto Trader", version="0.1.0")
    state = state or DashboardState()
    app.state.trader_state = state
    app.state.journal = journal

    @app.get("/api/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/state")
    async def get_state(request: Request) -> dict:
        s: DashboardState = request.app.state.trader_state
        return {
            "mode": s.mode,
            "pairs": list(s.pairs),
            "equity": s.equity,
            "cash": s.cash,
            "positions_value": s.positions_value,
            "realized_pnl": s.realized_pnl,
            "unrealized_pnl": s.unrealized_pnl,
            "drawdown": s.drawdown,
            "last_update": s.last_update.isoformat(),
        }

    @app.get("/api/orders")
    async def get_orders(request: Request, limit: int = 50) -> dict:
        j = request.app.state.journal
        if j is None:
            return {"orders": []}
        fills = await j.recent_fills(limit=limit)
        return {"orders": fills}

    @app.get("/api/signals")
    async def get_signals(request: Request, limit: int = 50) -> dict:
        j = request.app.state.journal
        if j is None:
            return {"signals": []}
        sigs = await j.recent_signals(limit=limit)
        return {"signals": sigs}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> str:
        s: DashboardState = request.app.state.trader_state
        # Minimal but functional — no JS framework, just a poll-every-5s page.
        return _render_index(s)

    return app


def _render_index(s: DashboardState) -> str:
    last = s.last_update.strftime("%Y-%m-%d %H:%M:%S UTC")
    pnl_color = "#22c55e" if s.realized_pnl >= 0 else "#ef4444"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>trader — {s.mode}</title>
<meta http-equiv="refresh" content="5">
<style>
  body {{ font-family: ui-monospace, "SF Mono", Menlo, monospace;
         background: #0a0a0a; color: #e5e5e5; margin: 2rem; }}
  h1 {{ font-weight: 500; }}
  .mode {{ color: #94a3b8; font-size: 0.9em; }}
  .grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 1rem; max-width: 800px; }}
  .card {{ background: #171717; padding: 1rem; border-radius: 6px; border: 1px solid #262626; }}
  .card .label {{ color: #94a3b8; font-size: 0.8em; }}
  .card .value {{ font-size: 1.4em; margin-top: 0.3rem; }}
  .pnl-pos {{ color: #22c55e; }}
  .pnl-neg {{ color: #ef4444; }}
  .last {{ color: #64748b; font-size: 0.8em; margin-top: 2rem; }}
</style>
</head>
<body>
<h1>crypto trader <span class="mode">[mode: {s.mode}]</span></h1>
<p>pairs: {", ".join(s.pairs) if s.pairs else "(none)"}</p>
<div class="grid">
  <div class="card">
    <div class="label">EQUITY</div>
    <div class="value">${s.equity:,.2f}</div>
  </div>
  <div class="card">
    <div class="label">CASH</div>
    <div class="value">${s.cash:,.2f}</div>
  </div>
  <div class="card">
    <div class="label">POSITIONS</div>
    <div class="value">${s.positions_value:,.2f}</div>
  </div>
  <div class="card">
    <div class="label">REALIZED P&L</div>
    <div class="value" style="color: {pnl_color}">${s.realized_pnl:+,.2f}</div>
  </div>
  <div class="card">
    <div class="label">UNREALIZED P&L</div>
    <div class="value" style="color: {pnl_color}">${s.unrealized_pnl:+,.2f}</div>
  </div>
  <div class="card">
    <div class="label">DRAWDOWN</div>
    <div class="value">{s.drawdown:.2%}</div>
  </div>
</div>
<p class="last">last update: {last} · auto-refresh every 5s</p>
</body>
</html>"""