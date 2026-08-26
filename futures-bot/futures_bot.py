#!/usr/bin/env python3
"""
Binance Futures candle bot — paper trading, all USDT perp markets.

Strategy (per symbol):
  - HTF (1h) trend filter: price above/below EMA50 → only take longs/shorts
  - LTF (5m) entry: EMA9 × EMA21 crossover
  - RSI(14) confirmation: no longs when OB, no shorts when OS
  - Volume spike: current candle volume > 1.5× 20-bar average
  - ATR(14) sizing: SL = 1.5×ATR, TP = 2.5×ATR (dynamic, not fixed %)
  - Concurrent fetch: ThreadPool over all 627 markets

Usage:
    python3 futures_bot.py              # run once
    python3 futures_bot.py --loop 60    # poll every 60s
    python3 futures_bot.py --report     # P&L summary
    python3 futures_bot.py --positions  # open positions
"""

import argparse
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import ccxt
import pandas as pd

# ── config ────────────────────────────────────────────────────────────────────
LTF            = "5m"
HTF            = "1h"
EMA_FAST       = 9
EMA_SLOW       = 21
EMA_TREND      = 50       # HTF trend filter
RSI_PERIOD     = 14
RSI_OB         = 68
RSI_OS         = 32
MACD_FAST      = 12
MACD_SLOW      = 26
MACD_SIG       = 9
VOL_MULT       = 1.5      # volume must be this × 20-bar avg
ATR_PERIOD     = 14
ATR_SL_MULT    = 1.5      # SL = 1.5 × ATR
ATR_TP_MULT    = 2.5      # TP = 2.5 × ATR (R:R ≈ 1.67)
POSITION_USDT  = 20       # notional per trade
# ── trading costs (Binance USDⓈ-M perp) ─────────────────────────────────────────
# Taker fee 0.05%/side; entry+exit are both market-on-signal → 0.10% round-trip on
# notional, deducted from realized pnl at close. Leverage multiplies notional, so it
# multiplies the fee too — there is no escaping the fee wall by sizing up.
FEE_RATE       = 0.0      # per side, fraction of notional. 0.0 = gross sim (fees OFF
                          # for now); set 0.0005 (Binance taker) to switch costs back on.
MAX_OPEN       = 20       # max concurrent positions
CANDLES_LTF    = 80
CANDLES_HTF    = 60
THREADS        = 20       # concurrent symbol fetchers

# min 24h volume in USDT to consider a market (skip illiquid)
MIN_VOLUME_USDT = 5_000_000

# ── runner leg (A/B): same entries, let winners run to a fixed % TP ─────────────
# Honest framing: this does NOT add edge. On the same (near-zero-edge) entries a
# wide fixed TP only reshapes the payoff — lower win-rate, fatter wins, same EV
# minus costs (the moonshot/lottery shape). It IS a clean A/B though: the existing
# ATR-exit book is the control (identical entries, tight exit). Tracked in a fully
# separate book (runner_*) so it never contaminates the main gate experiment.
RUNNER_ENABLED      = False  # DISABLED 2026-06-25: confirmed-worse A/B arm (eq ~$985, ~-$15 vs MAIN flat). Entry-gate only — the open runner positions still wind down via check_runner_exit (in-flight data records), just no NEW entries.
RUNNER_TP_PCT       = 0.15   # +15% take-profit (sits in the requested 10–20% band)
RUNNER_SL_PCT       = 0.05   # −5% stop → 3:1 reward:risk
RUNNER_MAX_HOLD_HRS = 72     # give the move time to actually reach +15%

# ── lev leg (A/B²): conviction-SIZED variant — "bet bigger on stronger predictions" ─
# Same entries + same wide runner exit, but NOTIONAL scales with the conviction score.
# The equal-weight runner book is its built-in CONTROL: if conviction-weighting beats
# equal-weighting (CI>0, n>=30, DSR), the bot's own conviction is informative and
# sizing-up is real edge. If it ties the runner, conviction is noise and "leverage"
# only amplified variance. HONEST RAILS: (1) leverage multiplies fees too — it does
# NOT escape the fee wall. (2) cap <=3x AND SL=-5% so max loss (-15%) can never
# liquidate (no fictional blow-up). (3) paper only, isolated book (lev_*).
LEV_ENABLED   = False  # DISABLED 2026-06-25: conviction-sizing amplified noise into bigger losses (eq ~$968, ~-$32, worst arm). Entry-gate only — open lev positions wind down normally.
LEV_MAX       = 3.0    # hard cap on the size multiplier (keeps -5% SL < liquidation)
# Conviction → leverage map. The OLD linear (1+12*score) saturated: live scores run
# 0.03–1.8 (median ~0.29), so 1+12*score blew past the cap on ~75% of entries → the
# book was just "always 3x" (= the all-in control), not conviction-VARYING. Fixed to a
# bounded ramp: lev = 1 + (MAX-1)*min(1, score/LEV_SCORE_HI). Calibrated to the REAL
# gated-entry score distribution (median ~0.29 over 26 archived real entries, range
# 0.03-1.78): HI=0.55 maps the median to ~2.0x (mid-range, max differentiation), the
# low tail to ~1.1x, and only top-conviction (score>=0.55, ~top decile) caps at 3x.
# Re-check vs the clean book once it accumulates; an earlier HI=0.80 skewed leverage
# low (median->1.7x) and muted the conviction signal the experiment is trying to detect.
LEV_SCORE_HI  = 0.55   # score at which leverage hits the 3x cap (top-decile conviction)

IMESSAGE_TARGET = "krisharyan@icloud.com"   # set to "" to disable
STATE_FILE = Path(__file__).parent / "paper_state.json"
LOG_FILE   = Path(__file__).parent / "futures_bot.log"

# ── exchange ──────────────────────────────────────────────────────────────────
exchange = ccxt.binance({
    "options": {"defaultType": "future"},
    "enableRateLimit": True,
})


# ── helpers ───────────────────────────────────────────────────────────────────
MAX_LOG_BYTES = 10 * 1024 * 1024   # rotate at 10MB

def log(msg: str):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{ts}  {msg}"
    print(line)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_LOG_BYTES:
            LOG_FILE.replace(LOG_FILE.with_suffix(".log.1"))
    except OSError:
        pass
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def imessage(msg: str):
    if not IMESSAGE_TARGET:
        return
    try:
        msg = msg.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Messages" to send "{msg}" to buddy "{IMESSAGE_TARGET}"'
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    except Exception:
        pass


def _migrate_fees(state: dict) -> dict:
    """One-time: trades booked before the fee model were recorded gross (no fee).
    Back-apply the round-trip fee they would have paid so stored equity isn't
    overstated. Idempotent via _fee_migrated; new trades carry a 'fee' key → skipped.
    Dormant while FEE_RATE == 0 (gross sim) — runs the once-off correction only if/when
    fees are switched on, so the whole pre-fee backlog is charged at that point."""
    if FEE_RATE <= 0 or state.get("_fee_migrated"):
        return state
    for clo, eqk in (("closed", "equity"),
                     ("runner_closed", "runner_equity"),
                     ("lev_closed", "lev_equity")):
        adj = sum(2 * FEE_RATE * POSITION_USDT * t.get("leverage", 1.0)
                  for t in state.get(clo, []) if "fee" not in t)
        if adj:
            state[eqk] = state.get(eqk, 1000.0) - adj
    state["_fee_migrated"] = True
    return state


def _void_repair_artifacts(state: dict) -> dict:
    """'repair' exits fire on corrupted position state (missing/NaN stops) and were
    booked by marking to the current price — which can itself be a garbage tick (the
    BTC 105000→63647 −$7.88 glitch). A corrupted position has no valid P&L basis, so
    void it at breakeven and reverse the fictional pnl out of equity. Idempotent."""
    if state.get("_repair_voided"):
        return state
    for clo, eqk in (("closed", "equity"),
                     ("runner_closed", "runner_equity"),
                     ("lev_closed", "lev_equity")):
        for t in state.get(clo, []):
            if t.get("reason") == "repair" and t.get("pnl"):
                state[eqk] = state.get(eqk, 1000.0) - t["pnl"]   # reverse fictional pnl
                t["voided_pnl"] = t["pnl"]
                t["pnl"] = 0.0
    state["_repair_voided"] = True
    return state


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return _void_repair_artifacts(_migrate_fees(json.loads(STATE_FILE.read_text())))
        except json.JSONDecodeError:
            # corrupt state — preserve it for forensics, start fresh
            backup = STATE_FILE.with_suffix(".json.corrupt")
            STATE_FILE.rename(backup)
            log(f"WARNING: corrupt state file moved to {backup.name}, starting fresh")
    return {"positions": {}, "closed": [], "equity": 1000.0, "scans": 0}


def save_state(state: dict):
    # atomic write: temp file + rename, so a mid-write kill never corrupts state
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)


def all_symbols(tickers: dict) -> list[str]:
    """All active USDT perps with sufficient 24h volume, sorted by volume desc."""
    result = []
    for sym, t in tickers.items():
        if not sym.endswith("/USDT:USDT"):
            continue
        vol = t.get("quoteVolume") or 0
        if vol >= MIN_VOLUME_USDT:
            result.append((sym, vol))
    result.sort(key=lambda x: x[1], reverse=True)
    return [s for s, _ in result]


# ── indicators ────────────────────────────────────────────────────────────────
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    c = df["close"]
    # EMAs
    df["ema_fast"] = c.ewm(span=EMA_FAST, adjust=False).mean()
    df["ema_slow"] = c.ewm(span=EMA_SLOW, adjust=False).mean()
    df["ema_trend"] = c.ewm(span=EMA_TREND, adjust=False).mean()
    # RSI
    delta = c.diff()
    gain  = delta.clip(lower=0).ewm(com=RSI_PERIOD - 1, adjust=False).mean()
    loss  = (-delta.clip(upper=0)).ewm(com=RSI_PERIOD - 1, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, 1e-9))
    # MACD
    ema12 = c.ewm(span=MACD_FAST, adjust=False).mean()
    ema26 = c.ewm(span=MACD_SLOW, adjust=False).mean()
    macd  = ema12 - ema26
    df["macd"]     = macd
    df["macd_sig"] = macd.ewm(span=MACD_SIG, adjust=False).mean()
    df["macd_hist"]= macd - df["macd_sig"]
    # ATR
    hl  = df["high"] - df["low"]
    hpc = (df["high"] - df["close"].shift()).abs()
    lpc = (df["low"]  - df["close"].shift()).abs()
    tr  = pd.concat([hl, hpc, lpc], axis=1).max(axis=1)
    df["atr"] = tr.ewm(com=ATR_PERIOD - 1, adjust=False).mean()
    # Volume ratio
    df["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()
    return df


def fetch_ltf(symbol: str) -> pd.DataFrame | None:
    try:
        raw = exchange.fetch_ohlcv(symbol, LTF, limit=CANDLES_LTF)
        if len(raw) < CANDLES_LTF:
            return None
        df = pd.DataFrame(raw, columns=["ts","open","high","low","close","volume"])
        return add_indicators(df)
    except Exception:
        return None


def fetch_htf(symbol: str) -> pd.DataFrame | None:
    try:
        raw = exchange.fetch_ohlcv(symbol, HTF, limit=CANDLES_HTF)
        if len(raw) < CANDLES_HTF:
            return None
        df = pd.DataFrame(raw, columns=["ts","open","high","low","close","volume"])
        df["ema_trend"] = df["close"].ewm(span=EMA_TREND, adjust=False).mean()
        return df
    except Exception:
        return None


def fetch_both(symbol: str) -> tuple[str, pd.DataFrame | None, pd.DataFrame | None]:
    return symbol, fetch_ltf(symbol), fetch_htf(symbol)


# ── signal logic ──────────────────────────────────────────────────────────────
def get_signal(ltf: pd.DataFrame, htf: pd.DataFrame) -> str | None:
    """Returns 'long', 'short', or None."""
    prev, last = ltf.iloc[-2], ltf.iloc[-1]
    h = htf.iloc[-1]

    # HTF trend filter
    htf_bull = h["close"] > h["ema_trend"]
    htf_bear = h["close"] < h["ema_trend"]

    # EMA crossover on LTF
    crossed_up   = prev["ema_fast"] <= prev["ema_slow"] and last["ema_fast"] > last["ema_slow"]
    crossed_down = prev["ema_fast"] >= prev["ema_slow"] and last["ema_fast"] < last["ema_slow"]

    rsi      = last["rsi"]
    macd_pos = last["macd_hist"] > 0
    macd_neg = last["macd_hist"] < 0
    vol_ok   = last["vol_ratio"] >= VOL_MULT

    if crossed_up and htf_bull and rsi < RSI_OB and macd_pos and vol_ok:
        return "long"
    if crossed_down and htf_bear and rsi > RSI_OS and macd_neg and vol_ok:
        return "short"
    return None


def conviction(ltf: pd.DataFrame) -> dict:
    """Signal-STRENGTH features at entry — LOGGED ONLY, never changes the entry rule
    or sizing. The entry signal is binary (vol_ratio>=1.5 passes/fails); this captures
    HOW FAR past the thresholds each setup is, so we can later test whether the bot's
    own conviction predicts bigger winners (the prerequisite to any conviction-sizing /
    leverage). Raw components stored so analysis isn't locked to one composite formula.
    Fully fail-soft → all-zero dict on any NaN/error (an entry never breaks on this)."""
    try:
        last = ltf.iloc[-1]
        atr  = float(last["atr"]); price = float(last["close"])
        vol_ratio = float(last["vol_ratio"])           # raw volume spike
        macd_hist = float(last["macd_hist"])           # raw momentum
        rsi       = float(last["rsi"])
        vol_excess = vol_ratio / VOL_MULT if VOL_MULT else 0.0   # x past the 1.5 gate (>=1)
        macd_atr   = (macd_hist / atr) if atr > 0 else 0.0       # momentum vs volatility (unitless)
        atr_pct    = (atr / price) if price > 0 else 0.0         # volatility regime
        # composite: strong only when BOTH the volume spike AND momentum-vs-vol are large
        score = round(vol_excess * abs(macd_atr), 4)
        return {"score": score, "vol_ratio": round(vol_ratio, 3),
                "macd_atr": round(macd_atr, 4), "rsi": round(rsi, 1),
                "atr_pct": round(atr_pct, 5)}
    except Exception:
        return {"score": 0.0, "vol_ratio": 0.0, "macd_atr": 0.0, "rsi": 0.0, "atr_pct": 0.0}


MAX_HOLD_HOURS = 24   # time-stop: close anything older than this

def check_exit(pos: dict, ltf: pd.DataFrame) -> tuple[bool, str]:
    """Returns (should_exit, reason)."""
    price = ltf.iloc[-1]["close"]
    entry = pos["entry"]
    side  = pos["side"]
    tp    = pos.get("tp")
    sl    = pos.get("sl")

    # corrupted position (missing or NaN stops) → close immediately
    if tp is None or sl is None or tp != tp or sl != sl:
        return True, "repair"

    # time-stop
    try:
        opened = datetime.fromisoformat(pos["opened"])
        age_h  = (datetime.now(timezone.utc) - opened).total_seconds() / 3600
        if age_h > MAX_HOLD_HOURS:
            return True, "time"
    except (KeyError, ValueError):
        pass

    if side == "long":
        if price >= tp: return True, "TP"
        if price <= sl: return True, "SL"
    else:
        if price <= tp: return True, "TP"
        if price >= sl: return True, "SL"

    # reversal crossover
    prev, last = ltf.iloc[-2], ltf.iloc[-1]
    rev_long  = prev["ema_fast"] >= prev["ema_slow"] and last["ema_fast"] < last["ema_slow"]
    rev_short = prev["ema_fast"] <= prev["ema_slow"] and last["ema_fast"] > last["ema_slow"]
    if side == "long"  and rev_long:  return True, "reversal"
    if side == "short" and rev_short: return True, "reversal"
    return False, ""


def check_runner_exit(pos: dict, ltf: pd.DataFrame) -> tuple[bool, str]:
    """Fixed-% exit for the runner leg: hold to +RUNNER_TP_PCT, stop at -RUNNER_SL_PCT,
    plus a longer time-stop. No reversal exit — the whole point is to sit through
    noise and let the winner run. Separate book; never touches the main position."""
    price = ltf.iloc[-1]["close"]
    entry = pos["entry"]
    side  = pos["side"]
    pnl_pct = (price - entry) / entry if side == "long" else (entry - price) / entry
    if pnl_pct >=  RUNNER_TP_PCT: return True, "TP"
    if pnl_pct <= -RUNNER_SL_PCT: return True, "SL"
    try:
        opened = datetime.fromisoformat(pos["opened"])
        age_h  = (datetime.now(timezone.utc) - opened).total_seconds() / 3600
        if age_h > RUNNER_MAX_HOLD_HRS:
            return True, "time"
    except (KeyError, ValueError):
        pass
    return False, ""


# ── core scan ─────────────────────────────────────────────────────────────────
LOCK_FILE = Path(__file__).parent / ".scan.lock"

def acquire_lock() -> bool:
    """Prevent two scans racing on the state file (manual + launchd)."""
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        # stale lock (>15 min old) → previous run died; take over
        try:
            if time.time() - LOCK_FILE.stat().st_mtime > 900:
                LOCK_FILE.unlink()
                return acquire_lock()
        except OSError:
            pass
        return False


def release_lock():
    try:
        LOCK_FILE.unlink()
    except OSError:
        pass


def run_once():
    if not acquire_lock():
        log("another scan is running — skipping this cycle")
        return
    try:
        _run_once_locked()
    finally:
        release_lock()


def _run_once_locked():
    state     = load_state()
    positions = state["positions"]
    closed    = state["closed"]
    # runner leg book (back-compat: older state files lack these keys)
    state.setdefault("runner_positions", {})
    state.setdefault("runner_closed", [])
    state.setdefault("runner_equity", 1000.0)
    runner_positions = state["runner_positions"]
    runner_closed    = state["runner_closed"]
    # lev leg book (conviction-sized; same back-compat default)
    state.setdefault("lev_positions", {})
    state.setdefault("lev_closed", [])
    state.setdefault("lev_equity", 1000.0)
    lev_positions = state["lev_positions"]
    lev_closed    = state["lev_closed"]
    state["scans"] = state.get("scans", 0) + 1

    log(f"── scan #{state['scans']}  open={len(positions)}  eq=${state['equity']:.2f} ──")

    # fetch all active symbols
    try:
        tickers = exchange.fetch_tickers()
        symbols = all_symbols(tickers)
    except Exception as e:
        log(f"  fetch_tickers error: {e}")
        save_state(state)
        return

    log(f"  {len(symbols)} liquid markets found")

    # symbols to check: open positions + new candidates
    to_check = list(set(list(positions.keys()) + list(runner_positions.keys())
                        + list(lev_positions.keys()) + symbols))

    # concurrent fetch
    results: dict[str, tuple] = {}
    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        futs = {pool.submit(fetch_both, sym): sym for sym in to_check}
        for fut in as_completed(futs):
            sym, ltf, htf = fut.result()
            results[sym] = (ltf, htf)

    # ── exits ──────────────────────────────────────────────────────────────────
    to_close = []
    for sym, pos in positions.items():
        ltf, _ = results.get(sym, (None, None))
        if ltf is None:
            continue
        should_exit, reason = check_exit(pos, ltf)
        if should_exit:
            price   = ltf.iloc[-1]["close"]
            entry   = pos["entry"]
            side    = pos["side"]
            pnl_pct = (price - entry) / entry if side == "long" else (entry - price) / entry
            gross   = pnl_pct * POSITION_USDT
            fee     = 2 * FEE_RATE * POSITION_USDT          # round-trip taker on notional
            if reason == "repair":      # corrupted state (NaN/missing stops) has no valid
                gross = fee = 0.0       # P&L basis → void at breakeven, never mark to a tick
            pnl_usd = gross - fee
            state["equity"] += pnl_usd
            record  = {
                "sym":    sym,
                "side":   side,
                "entry":  entry,
                "exit":   round(price, 8),
                "pnl":    round(pnl_usd, 4),
                "gross":  round(gross, 4),
                "fee":    round(fee, 4),
                "reason": reason,
                "ts":     datetime.now(timezone.utc).isoformat(),
                "conviction": pos.get("conviction"),
            }
            closed.append(record)
            to_close.append(sym)
            emoji = "✅" if pnl_usd > 0 else "❌"
            msg   = f"CLOSE {emoji} {sym} {side} pnl={pnl_usd:+.2f} [{reason}] eq=${state['equity']:.2f}"
            log(f"  {msg}")
            imessage(f"[futures-bot] {msg}")

    for sym in to_close:
        del positions[sym]

    # ── runner-leg exits (separate book, fixed-% exit) ───────────────────────────
    runner_to_close = []
    for sym, pos in runner_positions.items():
        ltf, _ = results.get(sym, (None, None))
        if ltf is None:
            continue
        should_exit, reason = check_runner_exit(pos, ltf)
        if should_exit:
            price   = ltf.iloc[-1]["close"]
            entry   = pos["entry"]
            side    = pos["side"]
            pnl_pct = (price - entry) / entry if side == "long" else (entry - price) / entry
            gross   = pnl_pct * POSITION_USDT
            fee     = 2 * FEE_RATE * POSITION_USDT          # round-trip taker on notional
            pnl_usd = gross - fee
            state["runner_equity"] = state.get("runner_equity", 1000.0) + pnl_usd
            runner_closed.append({
                "sym":     sym,
                "side":    side,
                "entry":   entry,
                "exit":    round(price, 8),
                "pnl":     round(pnl_usd, 4),
                "gross":   round(gross, 4),
                "fee":     round(fee, 4),
                "pnl_pct": round(pnl_pct, 4),
                "reason":  reason,
                "ts":      datetime.now(timezone.utc).isoformat(),
                "conviction": pos.get("conviction"),
            })
            runner_to_close.append(sym)
            emoji = "✅" if pnl_usd > 0 else "❌"
            log(f"  RUNNER {emoji} {sym} {side} pnl={pnl_usd:+.2f} ({pnl_pct:+.1%}) "
                f"[{reason}] req=${state['runner_equity']:.2f}")
    for sym in runner_to_close:
        del runner_positions[sym]

    # ── lev-leg exits (conviction-sized; same wide exit as runner, pnl × leverage) ──
    lev_to_close = []
    for sym, pos in lev_positions.items():
        ltf, _ = results.get(sym, (None, None))
        if ltf is None:
            continue
        should_exit, reason = check_runner_exit(pos, ltf)   # identical exit rule to runner
        if should_exit:
            price   = ltf.iloc[-1]["close"]
            entry   = pos["entry"]
            side    = pos["side"]
            lev     = pos.get("leverage", 1.0)
            pnl_pct = (price - entry) / entry if side == "long" else (entry - price) / entry
            gross   = pnl_pct * POSITION_USDT * lev      # size scaled by conviction
            fee     = 2 * FEE_RATE * POSITION_USDT * lev # leverage multiplies notional → fee
            pnl_usd = gross - fee
            state["lev_equity"] = state.get("lev_equity", 1000.0) + pnl_usd
            lev_closed.append({
                "sym":      sym,
                "side":     side,
                "entry":    entry,
                "exit":     round(price, 8),
                "pnl":      round(pnl_usd, 4),
                "gross":    round(gross, 4),
                "fee":      round(fee, 4),
                "pnl_pct":  round(pnl_pct, 4),
                "leverage": round(lev, 3),
                "reason":   reason,
                "ts":       datetime.now(timezone.utc).isoformat(),
                "conviction": pos.get("conviction"),
            })
            lev_to_close.append(sym)
            emoji = "✅" if pnl_usd > 0 else "❌"
            log(f"  LEV {emoji} {sym} {side} {lev:.2f}x pnl={pnl_usd:+.2f} ({pnl_pct:+.1%}) "
                f"[{reason}] lev_eq=${state['lev_equity']:.2f}")
    for sym in lev_to_close:
        del lev_positions[sym]

    # ── entries ────────────────────────────────────────────────────────────────
    new_entries = 0
    for sym in symbols:
        if sym in positions:
            continue
        if len(positions) >= MAX_OPEN:
            break
        ltf, htf = results.get(sym, (None, None))
        if ltf is None or htf is None:
            continue
        sig = get_signal(ltf, htf)
        if sig is None:
            continue

        price = ltf.iloc[-1]["close"]
        atr   = ltf.iloc[-1]["atr"]
        # NaN/zero ATR would produce NaN stops → position could never exit
        if not (atr > 0) or not (price > 0):
            continue
        if sig == "long":
            sl = price - ATR_SL_MULT * atr
            tp = price + ATR_TP_MULT * atr
        else:
            sl = price + ATR_SL_MULT * atr
            tp = price - ATR_TP_MULT * atr

        conv = conviction(ltf)   # signal-strength snapshot, logged only
        positions[sym] = {
            "side":   sig,
            "entry":  round(price, 8),
            "sl":     round(sl, 8),
            "tp":     round(tp, 8),
            "opened": datetime.now(timezone.utc).isoformat(),
            "conviction": conv,
        }
        new_entries += 1
        emoji = "🟢" if sig == "long" else "🔴"
        msg   = f"OPEN {emoji} {sym} {sig} @ {price:.4f}  sl={sl:.4f} tp={tp:.4f}"
        log(f"  {msg}")
        imessage(f"[futures-bot] {msg}")

        # mirror the SAME entry into the runner book (fixed +15% TP / −5% SL)
        if RUNNER_ENABLED and sym not in runner_positions and len(runner_positions) < MAX_OPEN:
            if sig == "long":
                rsl = price * (1 - RUNNER_SL_PCT)
                rtp = price * (1 + RUNNER_TP_PCT)
            else:
                rsl = price * (1 + RUNNER_SL_PCT)
                rtp = price * (1 - RUNNER_TP_PCT)
            runner_positions[sym] = {
                "side":   sig,
                "entry":  round(price, 8),
                "sl":     round(rsl, 8),
                "tp":     round(rtp, 8),
                "opened": datetime.now(timezone.utc).isoformat(),
                "conviction": conv,
            }

        # mirror into the lev book: open IFF the runner just opened this sym (couple to
        # runner so the two books hold IDENTICAL positions — runner is lev's control, so
        # they must differ ONLY in size, never in which entries they take). Same wide exit;
        # notional scaled by conviction via the bounded ramp (see LEV_SCORE_HI above).
        if LEV_ENABLED and sym in runner_positions and sym not in lev_positions:
            score = (conv or {}).get("score", 0.0)
            lev   = 1.0 + (LEV_MAX - 1.0) * min(1.0, max(0.0, score) / LEV_SCORE_HI)
            if sig == "long":
                lsl = price * (1 - RUNNER_SL_PCT)
                ltp = price * (1 + RUNNER_TP_PCT)
            else:
                lsl = price * (1 + RUNNER_SL_PCT)
                ltp = price * (1 - RUNNER_TP_PCT)
            lev_positions[sym] = {
                "side":     sig,
                "entry":    round(price, 8),
                "sl":       round(lsl, 8),
                "tp":       round(ltp, 8),
                "opened":   datetime.now(timezone.utc).isoformat(),
                "leverage": round(lev, 3),
                "conviction": conv,
            }

    summary = (f"scan #{state['scans']} done — "
               f"open={len(positions)}  new={new_entries}  exits={len(to_close)}  "
               f"eq=${state['equity']:.2f}  |  runner open={len(runner_positions)} "
               f"exits={len(runner_to_close)} req=${state['runner_equity']:.2f}"
               f"  |  lev open={len(lev_positions)} exits={len(lev_to_close)} "
               f"lev_eq=${state['lev_equity']:.2f}")
    log(f"  {summary}")
    save_state(state)


# ── report ────────────────────────────────────────────────────────────────────
def report():
    state  = load_state()
    closed = state["closed"]
    pos    = state["positions"]

    print(f"\n{'═'*60}")
    print(f"  Equity        : ${state['equity']:.2f}  (started $1000)")
    print(f"  Open positions: {len(pos)}")
    if closed:
        df   = pd.DataFrame(closed)
        wins = (df["pnl"] > 0).sum()
        n    = len(df)
        print(f"  Closed trades : {n}")
        print(f"  Win rate      : {wins/n*100:.1f}%")
        print(f"  Total P&L     : ${df['pnl'].sum():.2f}")
        print(f"  Avg per trade : ${df['pnl'].mean():.2f}")
        print(f"  Best          : ${df['pnl'].max():.2f}")
        print(f"  Worst         : ${df['pnl'].min():.2f}")
        print(f"{'═'*60}\n")
        print(df[["sym","side","entry","exit","pnl","reason","ts"]].to_string(index=False))
    else:
        print("  No closed trades yet.")
    print(f"{'═'*60}\n")

    # ── runner leg (hold-to-+15%) A/B vs the main ATR-exit book ──────────────────
    rclosed = state.get("runner_closed", [])
    print(f"  RUNNER LEG (hold to +{RUNNER_TP_PCT:.0%} / stop −{RUNNER_SL_PCT:.0%}, "
          f"same entries as control)")
    print(f"  Runner equity : ${state.get('runner_equity', 1000.0):.2f}  (started $1000)")
    print(f"  Runner open   : {len(state.get('runner_positions', {}))}")
    if rclosed:
        rdf  = pd.DataFrame(rclosed)
        rw   = (rdf["pnl"] > 0).sum()
        rn   = len(rdf)
        print(f"  Runner closed : {rn}")
        print(f"  Runner win%   : {rw/rn*100:.1f}%")
        print(f"  Runner P&L    : ${rdf['pnl'].sum():.2f}")
        print(f"  Runner avg    : ${rdf['pnl'].mean():.2f}/trade")
        print(f"  Runner best   : ${rdf['pnl'].max():.2f}   worst: ${rdf['pnl'].min():.2f}")
    else:
        print("  Runner closed : 0 (accumulating — first exits as +15%/−5%/72h hit)")

    # ── lev leg (conviction-SIZED) — control is the equal-weight runner above ────
    lclosed = state.get("lev_closed", [])
    print(f"  ─── LEV LEG (conviction-sized, ≤{LEV_MAX:.0f}x; control = runner above) ───")
    print(f"  Lev equity    : ${state.get('lev_equity', 1000.0):.2f}  (started $1000)")
    lpos = state.get("lev_positions", {})
    print(f"  Lev open      : {len(lpos)}"
          + (f"  (avg {sum(p.get('leverage',1) for p in lpos.values())/len(lpos):.2f}x)" if lpos else ""))
    if lclosed:
        ldf = pd.DataFrame(lclosed)
        lw  = (ldf["pnl"] > 0).sum(); ln = len(ldf)
        print(f"  Lev closed    : {ln}")
        print(f"  Lev win%      : {lw/ln*100:.1f}%")
        print(f"  Lev P&L       : ${ldf['pnl'].sum():.2f}")
        print(f"  Lev avg       : ${ldf['pnl'].mean():.2f}/trade  (avg {ldf['leverage'].mean():.2f}x)")
        print(f"  Lev best      : ${ldf['pnl'].max():.2f}   worst: ${ldf['pnl'].min():.2f}")
    else:
        print("  Lev closed    : 0 (accumulating — vs runner control)")
    print(f"{'═'*60}\n")


def show_positions():
    state = load_state()
    pos   = state["positions"]
    if not pos:
        print("No open positions.")
        return
    print(f"\n{'─'*70}")
    for sym, p in pos.items():
        print(f"  {sym:25s}  {p['side']:5s}  entry={p['entry']:.6f}  "
              f"sl={p['sl']:.6f}  tp={p['tp']:.6f}  opened={p['opened'][:19]}")
    print(f"{'─'*70}\n")


# ── entry ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--loop",      type=int, default=0)
    parser.add_argument("--report",    action="store_true")
    parser.add_argument("--positions", action="store_true")
    args = parser.parse_args()

    if args.report:
        report()
    elif args.positions:
        show_positions()
    elif args.loop:
        log(f"starting loop every {args.loop}s over all liquid USDT perps …")
        while True:
            try:
                run_once()
            except KeyboardInterrupt:
                break
            except Exception as e:
                log(f"ERROR: {e}")
            time.sleep(args.loop)
    else:
        run_once()
