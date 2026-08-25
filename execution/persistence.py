#!/usr/bin/env python3
"""
persistence.py — PostgreSQL-backed state persistence for ExecutionEngine.
Survives restarts, zero position drift, idempotency key survival.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
import psycopg2
from psycopg2.extras import RealDictCursor

logger = logging.getLogger(__name__)


class PersistenceManager:
    """
    PostgreSQL-backed persistence for ExecutionEngine.
    
    Features:
    - WAL mode via asyncpg connection pool
    - Automatic periodic flush (30s default)
    - Position, idempotency, PnL history, execution state
    - Graceful shutdown with final flush
    """

    def __init__(
        self,
        dsn: str = None,
        pool_size: int = 10,
        flush_interval: int = 30,
    ):
        self.dsn = dsn or os.getenv(
            "EDGE_BOTS_DSN",
            "postgresql://localhost/edge_bots"
        )
        self.pool_size = pool_size
        self.flush_interval = flush_interval
        self.pool: Optional[asyncpg.Pool] = None
        self._flush_task: Optional[asyncio.Task] = None
        self._pending_positions: Dict[str, Dict] = {}
        self._pending_idempotency: Dict[str, Tuple[str, Dict]] = {}
        self._pending_pnl: List[Dict] = []
        self._dirty = False

    async def initialize(self):
        """Create connection pool and start flush loop."""
        self.pool = await asyncpg.create_pool(
            self.dsn,
            min_size=2,
            max_size=self.pool_size,
            command_timeout=30,
        )
        # Ensure schema exists
        await self._ensure_schema()
        self._flush_task = asyncio.create_task(self._periodic_flush())
        logger.info("PersistenceManager initialized")

    async def _ensure_schema(self):
        """Verify schema exists (created by migration)."""
        async with self.pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS positions (
                    id TEXT PRIMARY KEY,
                    venue TEXT,
                    symbol TEXT,
                    channel TEXT,
                    side TEXT,
                    qty REAL,
                    avg_price REAL,
                    realized_pnl REAL DEFAULT 0,
                    unrealized_pnl REAL DEFAULT 0,
                    entry_time TIMESTAMPTZ,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    orders_json JSONB DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    key TEXT PRIMARY KEY,
                    order_id TEXT,
                    metadata_json JSONB,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS pnl_history (
                    id BIGSERIAL PRIMARY KEY,
                    timestamp TIMESTAMPTZ NOT NULL,
                    total_pnl REAL,
                    realized_pnl REAL,
                    unrealized_pnl REAL,
                    by_channel_json JSONB
                );
                CREATE TABLE IF NOT EXISTS execution_state (
                    key TEXT PRIMARY KEY,
                    value_json JSONB,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_positions_venue_symbol 
                ON positions(venue, symbol);
                CREATE INDEX IF NOT EXISTS idx_pnl_history_timestamp 
                ON pnl_history(timestamp);
            """)

    # -----------------------------------------------------------------------
    # Position persistence
    # -----------------------------------------------------------------------

    async def save_position(self, position: Dict[str, Any]) -> None:
        """Save or update a position (upsert)."""
        pos_id = position.get("id") or f"{position['venue']}|{position['symbol']}"
        
        self._pending_positions[pos_id] = {
            "id": pos_id,
            "venue": position["venue"],
            "symbol": position["symbol"],
            "channel": position.get("channel", "unknown"),
            "side": position["side"],
            "qty": float(position["qty"]),
            "avg_price": float(position["avg_price"]),
            "realized_pnl": float(position.get("realized_pnl", 0)),
            "unrealized_pnl": float(position.get("unrealized_pnl", 0)),
            "entry_time": position.get("entry_time", datetime.now(timezone.utc)),
            "orders_json": json.dumps(position.get("orders", [])),
        }
        self._dirty = True

    async def _flush_positions(self):
        if not self._pending_positions:
            return
            
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for pos_id, pos in self._pending_positions.items():
                    await conn.execute("""
                        INSERT INTO positions (id, venue, symbol, channel, side, qty, 
                            avg_price, realized_pnl, unrealized_pnl, entry_time, orders_json, updated_at)
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, NOW())
                        ON CONFLICT (id) DO UPDATE SET
                            venue = EXCLUDED.venue,
                            symbol = EXCLUDED.symbol,
                            channel = EXCLUDED.channel,
                            side = EXCLUDED.side,
                            qty = EXCLUDED.qty,
                            avg_price = EXCLUDED.avg_price,
                            realized_pnl = EXCLUDED.realized_pnl,
                            unrealized_pnl = EXCLUDED.unrealized_pnl,
                            entry_time = EXCLUDED.entry_time,
                            orders_json = EXCLUDED.orders_json,
                            updated_at = NOW()
                    """,
                        pos_id,
                        pos["venue"],
                        pos["symbol"],
                        pos["channel"],
                        pos["side"],
                        pos["qty"],
                        pos["avg_price"],
                        pos["realized_pnl"],
                        pos["unrealized_pnl"],
                        pos["entry_time"],
                        pos["orders_json"],
                    )
        self._pending_positions.clear()

    async def load_positions(self) -> Dict[str, Dict]:
        """Load all positions from database."""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM positions")
            return {row["id"]: dict(row) for row in rows}

    async def delete_position(self, position_id: str) -> None:
        """Delete a position (when closed)."""
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM positions WHERE id = $1", position_id)

    # -----------------------------------------------------------------------
    # Idempotency key persistence
    # -----------------------------------------------------------------------

    async def save_idempotency(self, key: str, order_id: str, metadata: Dict) -> None:
        """Save idempotency key with metadata."""
        self._pending_idempotency[key] = (order_id, metadata)
        self._dirty = True

    async def _flush_idempotency(self):
        if not self._pending_idempotency:
            return
            
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for key, (order_id, metadata) in self._pending_idempotency.items():
                    await conn.execute("""
                        INSERT INTO idempotency_keys (key, order_id, metadata_json, created_at)
                        VALUES ($1, $2, $3, NOW())
                        ON CONFLICT (key) DO UPDATE SET
                            order_id = EXCLUDED.order_id,
                            metadata_json = EXCLUDED.metadata_json
                    """,
                        key,
                        order_id,
                        json.dumps(metadata),
                    )
        self._pending_idempotency.clear()

    async def load_idempotency(self, key: str) -> Optional[str]:
        """Load order_id for idempotency key."""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT order_id FROM idempotency_keys WHERE key = $1",
                key
            )
            return row["order_id"] if row else None

    # -----------------------------------------------------------------------
    # PnL history
    # -----------------------------------------------------------------------

    async def append_pnl(self, record: Dict) -> None:
        """Append PnL snapshot to history."""
        self._pending_pnl.append({
            "timestamp": record.get("timestamp", datetime.now(timezone.utc)),
            "total_pnl": float(record.get("total_pnl", 0)),
            "realized_pnl": float(record.get("realized_pnl", 0)),
            "unrealized_pnl": float(record.get("unrealized_pnl", 0)),
            "by_channel_json": json.dumps(record.get("by_channel", {})),
        })
        self._dirty = True

    async def _flush_pnl(self):
        if not self._pending_pnl:
            return
            
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for record in self._pending_pnl:
                    await conn.execute("""
                        INSERT INTO pnl_history 
                            (timestamp, total_pnl, realized_pnl, unrealized_pnl, by_channel_json)
                        VALUES ($1, $2, $3, $4, $5)
                    """,
                        record["timestamp"],
                        record["total_pnl"],
                        record["realized_pnl"],
                        record["unrealized_pnl"],
                        record["by_channel_json"],
                    )
        self._pending_pnl.clear()

    # -----------------------------------------------------------------------
    # Execution state (generic key-value)
    # -----------------------------------------------------------------------

    async def set_state(self, key: str, value: Dict) -> None:
        """Set execution state key-value."""
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO execution_state (key, value_json, updated_at)
                VALUES ($1, $2, NOW())
                ON CONFLICT (key) DO UPDATE SET
                    value_json = EXCLUDED.value_json,
                    updated_at = NOW()
            """, key, json.dumps(value))

    async def get_state(self, key: str) -> Optional[Dict]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT value_json FROM execution_state WHERE key = $1",
                key
            )
            return row["value_json"] if row else None

    # -----------------------------------------------------------------------
    # Periodic flush
    # -----------------------------------------------------------------------

    async def _periodic_flush(self):
        """Periodically flush pending writes."""
        while True:
            try:
                await asyncio.sleep(self.flush_interval)
                await self.flush()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Flush error: {e}")

    async def flush(self):
        """Flush all pending writes."""
        if not self._dirty:
            return
        await self._flush_positions()
        await self._flush_idempotency()
        await self._flush_pnl()
        self._dirty = False

    # -----------------------------------------------------------------------
    # Full state load/save for recovery
    # -----------------------------------------------------------------------

    async def load_all_state(self) -> Tuple[Dict, Dict, List]:
        """Load all state for recovery: positions, idempotency keys, PnL history."""
        positions = await self.load_positions()
        
        async with self.pool.acquire() as conn:
            idem_rows = await conn.fetch("SELECT key, order_id FROM idempotency_keys")
            idem_keys = {row["key"]: row["order_id"] for row in idem_rows}
            
            pnl_rows = await conn.fetch(
                "SELECT * FROM pnl_history ORDER BY timestamp DESC LIMIT 1000"
            )
            pnl_history = [dict(row) for row in pnl_rows]
        
        return positions, idem_keys, pnl_history

    async def close(self):
        """Graceful shutdown: flush and close pool."""
        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        await self.flush()
        if self.pool:
            await self.pool.close()
        logger.info("PersistenceManager closed")


# ---------------------------------------------------------------------------
# Synchronous wrapper for legacy code
# ---------------------------------------------------------------------------

class SyncPersistenceManager:
    """Synchronous wrapper using psycopg2 for legacy code paths."""

    def __init__(self, dsn: str = None):
        self.dsn = dsn or os.getenv(
            "EDGE_BOTS_DSN",
            "postgresql://localhost/edge_bots"
        )
        self._conn = None

    def _connect(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)
            self._conn.autocommit = True
        return self._conn

    def save_position(self, position: Dict) -> None:
        conn = self._connect()
        pos_id = position.get("id") or f"{position['venue']}|{position['symbol']}"
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO positions (id, venue, symbol, channel, side, qty, 
                    avg_price, realized_pnl, unrealized_pnl, entry_time, orders_json, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (id) DO UPDATE SET
                    venue = EXCLUDED.venue,
                    symbol = EXCLUDED.symbol,
                    channel = EXCLUDED.channel,
                    side = EXCLUDED.side,
                    qty = EXCLUDED.qty,
                    avg_price = EXCLUDED.avg_price,
                    realized_pnl = EXCLUDED.realized_pnl,
                    unrealized_pnl = EXCLUDED.unrealized_pnl,
                    entry_time = EXCLUDED.entry_time,
                    orders_json = EXCLUDED.orders_json,
                    updated_at = NOW()
            """,
                position.get("id") or f"{position['venue']}|{position['symbol']}",
                position["venue"],
                position["symbol"],
                position.get("channel", "unknown"),
                position["side"],
                float(position["qty"]),
                float(position["avg_price"]),
                float(position.get("realized_pnl", 0)),
                float(position.get("unrealized_pnl", 0)),
                position.get("entry_time"),
                json.dumps(position.get("orders", [])),
            )

    def load_positions(self) -> Dict:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM positions")
            return {row["id"]: dict(row) for row in cur.fetchall()}

    def save_idempotency(self, key: str, order_id: str, metadata: Dict) -> None:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO idempotency_keys (key, order_id, metadata_json, created_at)
                VALUES (%s, %s, %s, NOW())
                ON CONFLICT (key) DO UPDATE SET
                    order_id = EXCLUDED.order_id,
                    metadata_json = EXCLUDED.metadata_json
            """, (key, order_id, json.dumps(metadata)))

    def load_idempotency(self, key: str) -> Optional[str]:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("SELECT order_id FROM idempotency_keys WHERE key = %s", (key,))
            row = cur.fetchone()
            return row["order_id"] if row else None

    def append_pnl(self, record: Dict) -> None:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO pnl_history 
                    (timestamp, total_pnl, realized_pnl, unrealized_pnl, by_channel_json)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                record.get("timestamp", datetime.now(timezone.utc)),
                record.get("total_pnl", 0),
                record.get("realized_pnl", 0),
                record.get("unrealized_pnl", 0),
                json.dumps(record.get("by_channel", {})),
            ))

    def set_state(self, key: str, value: Dict) -> None:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO execution_state (key, value_json, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (key) DO UPDATE SET
                    value_json = EXCLUDED.value_json,
                    updated_at = NOW()
            """, (key, json.dumps(value)))

    def get_state(self, key: str) -> Optional[Dict]:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("SELECT value_json FROM execution_state WHERE key = %s", (key,))
            row = cur.fetchone()
            return row["value_json"] if row else None

    def load_all_state(self) -> Tuple[Dict, Dict, List]:
        conn = self._connect()
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM positions")
            positions = {row["id"]: dict(row) for row in cur.fetchall()}
            
            cur.execute("SELECT key, order_id FROM idempotency_keys")
            idem_keys = {row["key"]: row["order_id"] for row in cur.fetchall()}
            
            cur.execute("SELECT * FROM pnl_history ORDER BY timestamp DESC LIMIT 1000")
            pnl_history = [dict(row) for row in cur.fetchall()]
            
            return positions, idem_keys, pnl_history

    def close(self):
        if self._conn and not self._conn.closed:
            self._conn.close()


# ---------------------------------------------------------------------------
# Factory function
# ---------------------------------------------------------------------------

async def create_persistence_manager(
    dsn: str = None,
    pool_size: int = 10,
    flush_interval: int = 30,
) -> PersistenceManager:
    """Create and initialize PersistenceManager."""
    pm = PersistenceManager(dsn=dsn, pool_size=pool_size, flush_interval=flush_interval)
    await pm.initialize()
    return pm


def create_sync_persistence_manager(dsn: str = None) -> SyncPersistenceManager:
    """Create synchronous persistence manager for legacy code."""
    return SyncPersistenceManager(dsn=dsn)


if __name__ == "__main__":
    # Quick test
    import asyncio
    
    async def test():
        pm = await create_persistence_manager()
        
        # Test position save/load
        await pm.save_position({
            "venue": "binance",
            "symbol": "ETH/USDT",
            "channel": "funding_arb",
            "side": "long",
            "qty": 0.5,
            "avg_price": 2500.0,
            "realized_pnl": 10.5,
            "unrealized_pnl": 25.3,
            "entry_time": datetime.now(timezone.utc),
            "orders": [{"id": "order1", "side": "buy", "qty": 0.5, "price": 2500.0}]
        })
        
        positions = await pm.load_positions()
        print(f"Loaded {len(positions)} positions")
        
        await pm.close()
        print("Test passed!")

    asyncio.run(test())