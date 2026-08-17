"""Obsidian live mirror — writes trader state to the vault frequently.

The polymarket `obsidian_snapshot.py` mirrors the trader into Obsidian every
6h via launchd. This module adds a per-write fast mirror (every 30s) so the
vault reflects fresh state between snapshot cycles.

Used by `src/main.py`'s snapshot loop. Fail-soft: if the vault isn't writable,
the bot keeps running and the 6h snapshot still catches up.

Output: writes to ~/Documents/PolymarketVault/Bot/crypto_trader_live.md
(overwriting what obsidian_snapshot.py wrote — same format, same path).
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

VAULT_BOT_PATH = Path.home() / "Documents" / "PolymarketVault" / "Bot" / "crypto_trader_live.md"
JOURNAL_DB = Path.home() / "trader" / "data" / "journal.db"


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()[:16]


def write_live_note(
    journal_db_path: Path | None = None,
    *,
    last_prices: dict[str, float] | None = None,
    positions: dict | None = None,
) -> bool:
    """Snapshot the trader's journal into the vault. Returns True on success.

    Idempotent — overwrites the existing crypto_trader_live.md with the same
    format obsidian_snapshot.py uses. If the journal doesn't exist yet, writes
    an "idle" placeholder so Obsidian backlinks don't break.
    """
    journal = journal_db_path or JOURNAL_DB
    if not journal.exists():
        # Bot hasn't run yet (or DB not initialized) — write idle placeholder
        try:
            VAULT_BOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            VAULT_BOT_PATH.write_text(
                f"""---
type: subsystem
status: idle
tags: [crypto, side-system]
updated: {_ts()}
---

# Crypto Trader — Live State

_Bot is not running or journal does not exist yet._

_Last checked: {_ts()}_

## How to start it
```bash
cd ~/trader
uv run python -m src.main
```

→ [[Bot/crypto_trader]] · [[memory/crypto-trader-2026-06-22]]
""",
                encoding="utf-8",
            )
        except Exception:
            return False
        return True

    conn = None
    try:
        conn = sqlite3.connect(str(journal))
        conn.row_factory = sqlite3.Row

        eq = conn.execute(
            "SELECT ts, equity, cash, positions_value, realized_pnl, "
            "unrealized_pnl, drawdown FROM equity_snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        fills = conn.execute(
            "SELECT ts, pair, side, qty, price, fee, mode FROM fills "
            "ORDER BY id DESC LIMIT 10"
        ).fetchall()
        signals = conn.execute(
            "SELECT ts, pair, side, strength, reason FROM signals "
            "ORDER BY id DESC LIMIT 10"
        ).fetchall()
        n_fills = conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        n_signals = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    except Exception as e:
        print(f"obsidian_mirror: db read error: {e}", file=sys.stderr)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    lines = [
        "---",
        "type: subsystem",
        "status: live",
        "tags: [crypto, side-system, paper-default]",
        "source: ~/trader/data/journal.db",
        "updated: " + _ts(),
        "---",
        "",
        "# Crypto Trader — Live State (fast mirror)",
        "",
        f"_Fast mirror (every 30s) — full snapshot every 6h via obsidian_snapshot.py · {_ts()}_",
        "",
        "## Current State",
        "",
    ]
    if eq:
        rl = eq["realized_pnl"]
        pnl_color = "🟢" if rl >= 0 else "🔴"
        lines.extend([
            "| Metric | Value |",
            "|---|---|",
            f"| **Equity** | ${eq['equity']:,.2f} |",
            f"| Cash | ${eq['cash']:,.2f} |",
            f"| Positions | ${eq['positions_value']:,.2f} |",
            f"| Realized P&L | {pnl_color} ${rl:+,.2f} |",
            f"| Unrealized P&L | ${eq['unrealized_pnl']:+,.2f} |",
            f"| Drawdown | {eq['drawdown']:.2%} |",
            f"| Last snapshot | `{eq['ts']}` |",
            "",
        ])
    else:
        lines.append("_No equity snapshots yet — bot warming up._\n")

    lines.extend([
        f"## Recent Fills (last {len(fills)}, total {n_fills} since boot)",
        "",
        "| Time | Pair | Side | Qty | Price | Fee | Mode |",
        "|---|---|---|---|---|---|---|",
    ])
    for f in fills:
        lines.append(
            f"| `{f['ts']}` | {f['pair']} | {f['side']} | "
            f"{f['qty']:.6f} | ${f['price']:,.2f} | ${f['fee']:.4f} | {f['mode']} |"
        )

    lines.extend([
        "",
        f"## Recent Signals (last {len(signals)}, total {n_signals})",
        "",
        "| Time | Pair | Side | Strength | Reason |",
        "|---|---|---|---|---|",
    ])
    for s in signals:
        r = (s["reason"][:80] + "…") if len(s["reason"]) > 80 else s["reason"]
        lines.append(
            f"| `{s['ts']}` | {s['pair']} | {s['side']} | "
            f"{s['strength']:.2f} | {r} |"
        )

    lines.extend([
        "",
        f"## Per-Pair State (W5)",
        "",
        "| Pair | Last price | Position qty | Avg entry | Mark value | Unrealized P&L |",
        "|---|---|---|---|---|---|",
    ])
    if positions:
        for pair, pos in sorted(positions.items()):
            if pos.qty == 0:
                continue
            lp = (last_prices or {}).get(pair, pos.avg_entry)
            mv = pos.market_value(lp)
            upnl = pos.unrealized_pnl(lp)
            lines.append(
                f"| {pair} | ${lp:,.2f} | {pos.qty:.6f} | ${pos.avg_entry:,.2f} | "
                f"${mv:,.2f} | ${upnl:+,.2f} |"
            )
    else:
        lines.append("| _no open positions_ | | | | | |")

        lines.extend([
            "",
            "## Wiring",
            "",
            "- Fast mirror: `~/trader/src/dashboard/obsidian_mirror.py` (every 60s)",
            "- Full snapshot: `obsidian_snapshot.py::snapshot_crypto_trader()` (every 6h)",
            "- Source of truth: `~/trader/data/journal.db` (SQLite)",
            "- Shared candle source (W4): `~/trader/data/candles_*.json`",
            "",
            "## Links",
            "",
            "- [[Bot/crypto_trader]] · [[Edges/crypto-trader]] · [[memory/crypto-trader-2026-06-22]]",
            "- [[Subsystems]] · [[hot]] · [[Decision Log]] · [[small-edges-die-on-the-spread]]",
            "",
        ])

    try:
        VAULT_BOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        VAULT_BOT_PATH.write_text("\n".join(lines), encoding="utf-8")
    except Exception as e:
        print(f"obsidian_mirror: vault write error: {e}", file=sys.stderr)
        return False
    return True