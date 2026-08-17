"""SQLite journal — async via aiosqlite.

Records:
  - signals: every strategy signal generated (for post-hoc review)
  - fills:   every fill the router produces (paper or live)
  - equity_snapshots: periodic equity + drawdown for the dashboard chart

Schema is created on first `init()`. The journal is the durable record —
the in-memory portfolio is rebuilt from it on startup if needed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair TEXT NOT NULL,
    side TEXT NOT NULL,
    strength REAL NOT NULL,
    reason TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signals_ts ON signals(ts DESC);
CREATE INDEX IF NOT EXISTS idx_signals_pair_ts ON signals(pair, ts DESC);

CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL NOT NULL,
    fee REAL NOT NULL,
    mode TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fills_ts ON fills(ts DESC);
CREATE INDEX IF NOT EXISTS idx_fills_pair_ts ON fills(pair, ts DESC);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    positions_value REAL NOT NULL,
    realized_pnl REAL NOT NULL,
    unrealized_pnl REAL NOT NULL,
    drawdown REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equity_ts ON equity_snapshots(ts DESC);
"""


class Journal:
    """Thin async wrapper over aiosqlite for the three tables."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        await self._conn.executescript(_SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def __aenter__(self) -> "Journal":
        await self.init()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    def _ensure(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Journal not initialized — call init() first")
        return self._conn

    # --- signals ----------------------------------------------------------

    async def record_signal(
        self,
        *,
        pair: str,
        side: str,
        strength: float,
        reason: str,
        ts: datetime,
    ) -> int:
        conn = self._ensure()
        cur = await conn.execute(
            "INSERT INTO signals (pair, side, strength, reason, ts) VALUES (?, ?, ?, ?, ?)",
            (pair, side, float(strength), reason, ts.isoformat()),
        )
        await conn.commit()
        return cur.lastrowid or 0

    async def recent_signals(self, limit: int = 50, pair: str | None = None) -> list[dict]:
        conn = self._ensure()
        if pair is not None:
            cur = await conn.execute(
                "SELECT id, pair, side, strength, reason, ts FROM signals "
                "WHERE pair = ? ORDER BY ts DESC LIMIT ?",
                (pair, limit),
            )
        else:
            cur = await conn.execute(
                "SELECT id, pair, side, strength, reason, ts FROM signals "
                "ORDER BY ts DESC LIMIT ?",
                (limit,),
            )
        rows = await cur.fetchall()
        return [
            {"id": r[0], "pair": r[1], "side": r[2], "strength": r[3], "reason": r[4], "ts": r[5]}
            for r in rows
        ]

    # --- fills ------------------------------------------------------------

    async def record_fill(
        self,
        *,
        pair: str,
        side: str,
        qty: float,
        price: float,
        fee: float,
        mode: str,
        ts: datetime | None = None,
    ) -> int:
        conn = self._ensure()
        ts_iso = (ts or datetime.now(timezone.utc)).isoformat()
        cur = await conn.execute(
            "INSERT INTO fills (pair, side, qty, price, fee, mode, ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pair, side, float(qty), float(price), float(fee), mode, ts_iso),
        )
        await conn.commit()
        return cur.lastrowid or 0

    async def recent_fills(self, limit: int = 50, pair: str | None = None) -> list[dict]:
        conn = self._ensure()
        if pair is not None:
            cur = await conn.execute(
                "SELECT id, pair, side, qty, price, fee, mode, ts FROM fills "
                "WHERE pair = ? ORDER BY ts DESC LIMIT ?",
                (pair, limit),
            )
        else:
            cur = await conn.execute(
                "SELECT id, pair, side, qty, price, fee, mode, ts FROM fills "
                "ORDER BY ts DESC LIMIT ?",
                (limit,),
            )
        rows = await cur.fetchall()
        return [
            {"id": r[0], "pair": r[1], "side": r[2], "qty": r[3],
             "price": r[4], "fee": r[5], "mode": r[6], "ts": r[7]}
            for r in rows
        ]

    # --- equity snapshots -------------------------------------------------

    async def record_equity(
        self,
        *,
        ts: datetime,
        equity: float,
        cash: float,
        positions_value: float,
        realized_pnl: float,
        unrealized_pnl: float,
        drawdown: float,
    ) -> int:
        conn = self._ensure()
        cur = await conn.execute(
            "INSERT INTO equity_snapshots "
            "(ts, equity, cash, positions_value, realized_pnl, unrealized_pnl, drawdown) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts.isoformat(), float(equity), float(cash), float(positions_value),
             float(realized_pnl), float(unrealized_pnl), float(drawdown)),
        )
        await conn.commit()
        return cur.lastrowid or 0

    async def recent_equity(
        self,
        limit: int = 200,
        since: datetime | None = None,
    ) -> list[dict]:
        conn = self._ensure()
        if since is not None:
            cur = await conn.execute(
                "SELECT id, ts, equity, cash, positions_value, realized_pnl, "
                "unrealized_pnl, drawdown FROM equity_snapshots "
                "WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (since.isoformat(), limit),
            )
        else:
            cur = await conn.execute(
                "SELECT id, ts, equity, cash, positions_value, realized_pnl, "
                "unrealized_pnl, drawdown FROM equity_snapshots "
                "ORDER BY ts DESC LIMIT ?",
                (limit,),
            )
        rows = await cur.fetchall()
        return [
            {"id": r[0], "ts": r[1], "equity": r[2], "cash": r[3],
             "positions_value": r[4], "realized_pnl": r[5], "unrealized_pnl": r[6],
             "drawdown": r[7]}
            for r in rows
        ]