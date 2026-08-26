"""Pydantic models for dashboard API."""
from typing import List, Optional, Dict, Any
from pydantic import BaseModel
from datetime import datetime


class Position(BaseModel):
    sym: str
    side: str
    entry_price: float
    current_price: float
    pnl: float
    hold_h: float
    venue: Optional[str] = None
    timeframe: Optional[str] = None


class BotState(BaseModel):
    name: str
    equity: float
    pnl: float
    open_positions: int
    closed_trades: int
    scans: int
    win_rate: Optional[float] = None
    timeframe: Optional[str] = None
    fee_drag_pct: Optional[float] = None
    basis_drag_pct: Optional[float] = None


class GateVerdict(BaseModel):
    bot: str
    verdict: str
    n: int
    mean_pnl: Optional[float] = None
    ci_low: Optional[float] = None
    ci_high: Optional[float] = None
    sharpe: Optional[float] = None
    dsr: Optional[float] = None
    control_mean: Optional[float] = None
    control_n: Optional[int] = None
    detail: str


class SignalBusMessage(BaseModel):
    source: str
    signal_type: str
    payload: Dict[str, Any]
    timestamp: float
    timeframe: str
    venue: str


class FleetSummary(BaseModel):
    total_equity: float
    total_pnl: float
    total_open_positions: int
    total_closed_trades: int
    bots_healthy: int
    bots_total: int
    gate_verdicts: Dict[str, str]
    timestamp: str


class ChannelHit(BaseModel):
    key: str
    desc: str
    held_count: int


class ProfitMonitorState(BaseModel):
    signals: List[str]
    pending: List[str]
    near: Dict[str, str]
    runs: int
    stats: Dict[str, Dict[str, int]]
    timestamp: str