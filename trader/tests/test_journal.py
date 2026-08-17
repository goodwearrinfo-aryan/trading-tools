"""SQLite journal tests.

We use an in-memory SQLite DB for tests (one per test via fixture).
The journal records signals, fills, and equity snapshots — the three
tables the dashboard reads from.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import aiosqlite
import pytest

from src.journal.db import Journal


@pytest.fixture
async def journal(tmp_path: Path) -> Journal:
    db_path = tmp_path / "test_journal.db"
    j = Journal(db_path)
    await j.init()
    yield j
    await j.close()


# --- schema ----------------------------------------------------------------


async def test_init_creates_tables(journal: Journal):
    async with aiosqlite.connect(journal.path) as db:
        cur = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [r[0] for r in await cur.fetchall()]
    assert "signals" in tables
    assert "fills" in tables
    assert "equity_snapshots" in tables


# --- signals ---------------------------------------------------------------


async def test_record_and_retrieve_signal(journal: Journal):
    ts = datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    sid = await journal.record_signal(
        pair="BTC/USDT", side="buy", strength=0.8, reason="rsi_oversold",
        ts=ts,
    )
    assert sid > 0
    signals = await journal.recent_signals(limit=10)
    assert len(signals) == 1
    s = signals[0]
    assert s["pair"] == "BTC/USDT"
    assert s["side"] == "buy"
    assert s["strength"] == pytest.approx(0.8)
    assert s["reason"] == "rsi_oversold"


async def test_recent_signals_orders_newest_first(journal: Journal):
    for i in range(5):
        await journal.record_signal(
            pair="BTC/USDT", side="buy", strength=0.5, reason=f"reason-{i}",
            ts=datetime(2026, 6, 22, 12, i, tzinfo=timezone.utc),
        )
    sigs = await journal.recent_signals(limit=3)
    assert len(sigs) == 3
    # Newest should be i=4 (minute 4)
    assert sigs[0]["reason"] == "reason-4"


# --- fills -----------------------------------------------------------------


async def test_record_and_retrieve_fill(journal: Journal):
    ts = datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    fid = await journal.record_fill(
        pair="BTC/USDT", side="buy", qty=0.01, price=50000.0,
        fee=0.5, mode="paper", ts=ts,
    )
    assert fid > 0
    fills = await journal.recent_fills(limit=10)
    assert len(fills) == 1
    f = fills[0]
    assert f["pair"] == "BTC/USDT"
    assert f["side"] == "buy"
    assert f["qty"] == pytest.approx(0.01)
    assert f["price"] == pytest.approx(50000.0)
    assert f["mode"] == "paper"


async def test_recent_fills_filtered_by_pair(journal: Journal):
    for pair, side in [("BTC/USDT", "buy"), ("ETH/USDT", "buy"), ("BTC/USDT", "sell")]:
        await journal.record_fill(pair=pair, side=side, qty=0.01, price=100.0, fee=0.1, mode="paper")
    btc_fills = await journal.recent_fills(limit=10, pair="BTC/USDT")
    assert len(btc_fills) == 2
    assert all(f["pair"] == "BTC/USDT" for f in btc_fills)


# --- equity snapshots ------------------------------------------------------


async def test_record_and_retrieve_equity_snapshot(journal: Journal):
    ts = datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    await journal.record_equity(
        ts=ts, equity=10000.0, cash=5000.0, positions_value=5000.0,
        realized_pnl=0.0, unrealized_pnl=0.0, drawdown=0.0,
    )
    snaps = await journal.recent_equity(limit=10)
    assert len(snaps) == 1
    s = snaps[0]
    assert s["equity"] == pytest.approx(10000.0)
    assert s["drawdown"] == pytest.approx(0.0)


async def test_equity_snapshots_can_be_filtered_by_time(journal: Journal):
    base = datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc)
    for i in range(5):
        await journal.record_equity(
            ts=base.replace(minute=i), equity=10000.0 + i,
            cash=5000.0, positions_value=5000.0,
            realized_pnl=0.0, unrealized_pnl=0.0, drawdown=0.0,
        )
    snaps_after = await journal.recent_equity(limit=10, since=base.replace(minute=2))
    assert len(snaps_after) == 3  # minutes 2, 3, 4