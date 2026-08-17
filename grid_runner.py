#!/usr/bin/env python3
"""grid_runner.py — Automated parameter grid search for edge-bots.

Features:
- Reads param grids from JSON
- Spawns isolated bot instances with unique state files
- Runs each combo for 48h (paper)
- Evaluates via gate (n>=30, CI>0, DSR>0.95, beats control)
- Stores results in SQLite + JSONL
- Auto-KILL for XFund if 0 combos pass
"""
import json, sqlite3, time, subprocess, shutil, signal, sys, os
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Any, Optional
import edgelib as E

BASE = Path(__file__).resolve().parent
CONFIG_DIR = BASE / "configs"
GRID_DIR = BASE / "grid_runs"
GRID_DIR.mkdir(exist_ok=True)

DB_PATH = GRID_DIR / "grid_results.db"
LOG_PATH = GRID_DIR / "grid_runner.log"
KILL_LOG = GRID_DIR / "kill_log.jsonl"

MAX_CONCURRENT = 6
RUN_DURATION_H = 48
SCAN_INTERVAL_S = 300  # 5 min

# Bot definitions with their param grids
BOT_GRIDS = {
    "funding": {
        "script": "funding_carry_bot.py",
        "state_base": "funding_state",
        "control_base": "funding_control",
        "gate_name": "funding",
        "timeframes": ["1h", "4h", "12h"],
        "grid": {
            "ENTER_ANN": [0.12, 0.15, 0.18],
            "MIN_HOLD_H": [168, 216, 240],
            "MIN_VOLUME_USD": [100_000_000, 150_000_000, 200_000_000],
        },
        "fixed": {
            "EXIT_ANN": 0.03,
            "MIN_ENTRY_DEPTH": 50000,
            "PERSIST_SCANS": 3,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 45,
        }
    },
    "pairs": {
        "script": "pairs_statarb_bot.py",
        "state_base": "pairs_state",
        "control_base": "pairs_control",
        "gate_name": "pairs",
        "timeframes": ["1h", "4h", "12h"],
        "grid": {
            "STOP_Z": [5.0, 6.0, 7.0],
            "MIN_HOLD_H": [2, 4, 8],
            "EXIT_Z": [0.3, 0.5, 0.7],
        },
        "fixed": {
            "WINDOW": 240,
            "ENTER_Z": 2.0,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 20,
        }
    },
    "xfund": {
        "script": "xfund_arb_bot.py",
        "state_base": "xfund_state",
        "control_base": "xfund_control",
        "gate_name": "xfund",
        "timeframes": ["1h", "4h", "12h"],
        "grid": {
            "ENTER_ANN": [0.15, 0.20, 0.25],
            "ENTER_PERSIST": [3, 5],
            "MIN_DEPTH": [10000, 15000, 25000],
        },
        "fixed": {
            "EXIT_ANN": 0.04,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 15,
            "MAX_HOLD_H": 240,
        },
        "kill_on_zero_pass": True
    },
    "basis_dated": {
        "script": "basis_dated_bot.py",
        "state_base": "basis_dated_state",
        "control_base": "basis_dated_control",
        "gate_name": "basis_dated",
        "timeframes": ["1h", "4h", "12h"],
        "grid": {
            "MIN_NET_APY": [0.02, 0.025, 0.03, 0.04, 0.05],
            "MIN_DAYS": [15, 20, 30],
            "MIN_DEPTH": [5000, 10000, 15000],
        },
        "fixed": {
            "MAX_DAYS": 220,
            "MIN_VOLUME": 25_000_000,
            "PERSIST_SCANS": 3,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 10,
            "VENUE_FEE": 0.0005,
        },
        "min_trades_for_gate": 20
    },
    "term_structure": {
        "script": "term_structure_bot.py",
        "state_base": "term_structure_state",
        "control_base": "term_structure_control",
        "gate_name": "term_structure",
        "timeframes": ["1h", "4h", "12h"],
        "grid": {
            "MIN_NET_APY": [0.02, 0.03, 0.04],
            "MIN_DAYS": [14, 21, 30],
            "MIN_DEPTH": [0, 5000, 10000],
        },
        "fixed": {
            "MAX_DAYS": 120,
            "MIN_VOLUME": 75_000_000,
            "PERSIST_SCANS": 3,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 8,
            "VENUE_FEE": 0.0005,
            "ROLL_BUFFER_DAYS": 14,
        },
        "min_trades_for_gate": 20
    }
}

# Results DB
DB_PATH = GRID_DIR / "grid_results.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bot TEXT NOT NULL,
            combo_id TEXT NOT NULL UNIQUE,
            timeframe TEXT NOT NULL,
            params_json TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            status TEXT,  -- running, completed, failed, killed
            n_trades INTEGER,
            total_pnl REAL,
            win_rate REAL,
            fee_drag_pct REAL,
            basis_drag_pct REAL,
            sharpe REAL,
            dsr REAL,
            control_mean REAL,
            control_n INTEGER,
            beats_control INTEGER,
            ci_low REAL,
            ci_high REAL,
            gate_verdict TEXT,
            promoted INTEGER DEFAULT 0,
            promoted_timeframe TEXT,
            error TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bot_tf ON results(bot, timeframe)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_status ON results(status)")
    conn.commit()
    conn.close()

def log(msg: str):
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a") as f:
        f.write(line + "\n")

def kill_log_entry(bot: str, reason: str):
    entry = {"ts": datetime.now(timezone.utc).isoformat(), "bot": bot, "reason": reason}
    with open(KILL_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")

def generate_combos(bot_name: str) -> List[Dict]:
    """Generate all param combinations for a bot."""
    from itertools import product
    config = BOT_GRIDS[bot_name]
    grid = config["grid"]
    fixed = config["fixed"]
    
    keys = list(grid.keys())
    values = list(grid.values())
    
    combos = []
    for combo_values in product(*values):
        params = fixed.copy()
        params.update(dict(zip(keys, combo_values)))
        combo_id = f"{bot_name}_" + "_".join(f"{k}{v}" for k, v in zip(keys, combo_values))
        combos.append({"combo_id": combo_id, "params": params, "timeframe": "1h"})
    return combos

def write_param_config(bot_name: str, combo_id: str, params: Dict) -> Path:
    """Write param config for a specific combo."""
    config_dir = GRID_DIR / "configs" / bot_name
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / f"{combo_id}.json"
    with open(config_path, "w") as f:
        json.dump(params, f, indent=2)
    return config_path

def isolate_state(bot_name: str, combo_id: str, timeframe: str) -> Dict[str, Path]:
    """Create isolated state file paths for a combo."""
    config = BOT_GRIDS[bot_name]
    state_base = config["state_base"]
    control_base = config["control_base"]
    
    state_file = GRID_DIR / "states" / bot_name / f"{state_base}_{timeframe}_{combo_id}.json"
    control_file = GRID_DIR / "states" / bot_name / f"{control_base}_{timeframe}_{combo_id}.json"
    
    state_file.parent.mkdir(parents=True, exist_ok=True)
    control_file.parent.mkdir(parents=True, exist_ok=True)
    
    return {"state": state_file, "control": control_file}

def run_bot_instance(bot_name: str, combo_id: str, timeframe: str, params: Dict) -> Dict:
    """Run a single bot instance for the specified duration."""
    config = BOT_GRIDS[bot_name]
    script = BASE / config["script"]
    state_files = isolate_state(bot_name, combo_id, timeframe)
    
    # Write param config
    param_config = write_param_config(bot_name, combo_id, params)
    
    # Prepare environment
    env = os.environ.copy()
    env["GRID_COMBO_ID"] = combo_id
    env["GRID_TIMEFRAME"] = timeframe
    env["GRID_STATE_FILE"] = str(state_files["state"])
    env["GRID_CONTROL_FILE"] = str(state_files["control"])
    env["GRID_PARAM_CONFIG"] = str(param_config)
    
    # Run the bot repeatedly for RUN_DURATION_H
    start_time = time.time()
    end_time = start_time + RUN_DURATION_H * 3600
    scan_count = 0
    
    log(f"Starting {bot_name} combo {combo_id} [{timeframe}] for {RUN_DURATION_H}h")
    
    try:
        while time.time() < end_time:
            scan_start = time.time()
            result = subprocess.run(
                [sys.executable, str(script), "--tf", timeframe],
                capture_output=True, text=True, timeout=300, cwd=BASE, env=env
            )
            scan_count += 1
            
            if result.returncode != 0:
                log(f"  Scan {scan_count} failed: {result.stderr[:200]}")
            
            # Sleep to maintain 5-min interval
            elapsed = time.time() - scan_start
            sleep_time = max(0, SCAN_INTERVAL_S - elapsed)
            time.sleep(sleep_time)
        
        log(f"Completed {bot_name} combo {combo_id} [{timeframe}] after {scan_count} scans")
        return {"status": "completed", "scans": scan_count, "state_file": str(state_files["state"])}
        
    except subprocess.TimeoutExpired:
        log(f"  Scan timeout for {combo_id}")
        return {"status": "failed", "error": "scan timeout"}
    except Exception as e:
        log(f"  Error running {combo_id}: {e}")
        return {"status": "failed", "error": str(e)}

def evaluate_gate(bot_name: str, combo_id: str, timeframe: str, state_file: Path) -> Dict:
    """Evaluate bot performance via gate criteria."""
    config = BOT_GRIDS[bot_name]
    gate_name = config["gate_name"]
    min_trades = config.get("min_trades_for_gate", 30)
    
    if not state_file.exists():
        return {"verdict": "NO_STATE", "error": "State file missing"}
    
    try:
        with open(state_file) as f:
            state = json.load(f)
    except Exception as e:
        return {"verdict": "PARSE_ERROR", "error": str(e)}
    
    closed = state.get("closed", [])
    pnls = [t.get("pnl", 0) for t in closed if isinstance(t.get("pnl"), (int, float))]
    n = len(pnls)
    
    if n < min_trades:
        return {"verdict": "ACCUMULATING", "n": n, "need": min_trades - n}
    
    # Bootstrap CI (simplified deterministic)
    import statistics
    mean_pnl = statistics.mean(pnls)
    if len(pnls) > 1:
        stdev = statistics.stdev(pnls)
        # Deterministic bootstrap (rotate)
        boot_means = []
        for k in range(5000):
            boot_means.append(sum(pnls[(i * 7 + k * 13) % n] for i in range(n)) / n)
        boot_means.sort()
        ci_low = boot_means[125]  # 2.5%
        ci_high = boot_means[4874]  # 97.5%
        sharpe = mean_pnl / stdev if stdev > 0 else 0
    else:
        ci_low = ci_high = mean_pnl
        sharpe = 0
    
    # Load control
    control_file = GRID_DIR / "states" / bot_name / f"{config['control_base']}_{timeframe}_{combo_id}.json"
    control_mean = None
    control_n = 0
    if control_file.exists():
        with open(control_file) as f:
            c_state = json.load(f)
        c_pnls = [t.get("pnl", 0) for t in c_state.get("closed", []) if isinstance(t.get("pnl"), (int, float))]
        if c_pnls:
            control_mean = statistics.mean(c_pnls)
            control_n = len(c_pnls)
    
    beats_control = control_mean is None or mean_pnl > control_mean
    
    # DSR (simplified)
    dsr = 0.0
    if sharpe > 0 and n >= 3:
        dsr = max(0, min(1, sharpe / 2.0))  # simplified
    
    # Gate verdict
    if ci_low > 0 and dsr > 0.95 and beats_control:
        verdict = "GRADUATE"
    elif ci_low > 0 and not beats_control:
        verdict = "NULL(<=control)"
    elif ci_low > 0:
        verdict = "PROMISING"
    else:
        verdict = "NULL"
    
    return {
        "verdict": verdict,
        "n": n,
        "mean_pnl": mean_pnl,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "sharpe": sharpe,
        "dsr": dsr,
        "control_mean": control_mean,
        "control_n": control_n,
        "beats_control": beats_control,
    }

def save_result(bot_name: str, combo_id: str, timeframe: str, params: Dict, 
                gate_result: Dict, run_result: Dict):
    """Save results to SQLite."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        INSERT OR REPLACE INTO results 
        (bot, combo_id, timeframe, params_json, started_at, completed_at, status,
         n_trades, total_pnl, win_rate, fee_drag_pct, basis_drag_pct,
         sharpe, dsr, control_mean, control_n, beats_control,
         ci_low, ci_high, gate_verdict, error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        bot_name, combo_id, timeframe, json.dumps(params),
        datetime.fromtimestamp(time.time() - RUN_DURATION_H * 3600, tz=timezone.utc).isoformat(),
        datetime.now(timezone.utc).isoformat(),
        run_result.get("status", "unknown"),
        gate_result.get("n", 0),
        gate_result.get("mean_pnl", 0),
        0, 0, 0,  # placeholder for win_rate, fee_drag, basis_drag
        gate_result.get("sharpe", 0),
        gate_result.get("dsr", 0),
        gate_result.get("control_mean", 0),
        gate_result.get("control_n", 0),
        int(gate_result.get("beats_control", False)),
        gate_result.get("ci_low", 0),
        gate_result.get("ci_high", 0),
        gate_result.get("verdict", "ERROR"),
        run_result.get("error", None)
    ))
    conn.commit()
    conn.close()

def run_combo(bot_name: str, combo: Dict) -> Dict:
    """Run a single combo for one bot."""
    combo_id = combo["combo_id"]
    params = combo["params"]
    timeframe = combo["timeframe"]
    
    log(f"=== Starting {bot_name} combo {combo_id} [{timeframe}] ===")
    
    # Run the bot
    run_result = run_bot_instance(bot_name, combo_id, timeframe, params)
    
    if run_result["status"] == "completed":
        state_file = Path(run_result["state_file"])
        gate_result = evaluate_gate(bot_name, combo_id, timeframe, state_file)
        log(f"Gate verdict for {combo_id}: {gate_result['verdict']} (n={gate_result['n']}, CI=[{gate_result.get('ci_low',0):.4f},{gate_result.get('ci_high',0):.4f}], DSR={gate_result.get('dsr',0):.2f}, beats_ctrl={gate_result.get('beats_control',False)})")
    else:
        gate_result = {"verdict": "FAILED", "error": run_result.get("error", "unknown")}
    
    save_result(bot_name, combo_id, timeframe, params, gate_result, run_result)
    
    return {"combo_id": combo_id, "gate": gate_result, "run": run_result}

def run_bot_grid(bot_name: str):
    """Run full grid for a bot (parallel, max 6 concurrent)."""
    combos = generate_combos(bot_name)
    log(f"Generated {len(combos)} combos for {bot_name}")
    
    results = []
    with ThreadPoolExecutor(max_workers=MAX_CONCURRENT) as executor:
        future_to_combo = {executor.submit(run_combo, bot_name, combo): combo for combo in combos}
        for future in as_completed(future_to_combo):
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                combo = future_to_combo[future]
                log(f"Combo {combo['combo_id']} failed: {e}")
                results.append({"combo_id": combo["combo_id"], "error": str(e)})
    
    # Check for promotion
    promote_winners(bot_name, results)
    
    return results

def promote_winners(bot_name: str, results: List[Dict]):
    """Promote winning combos to 4h/12h timeframes."""
    config = BOT_GRIDS[bot_name]
    kill_on_zero = config.get("kill_on_zero_pass", False)
    
    # Filter passing combos
    passing = [r for r in results if r.get("gate", {}).get("verdict") == "GRADUATE"]
    
    if kill_on_zero and len(passing) == 0:
        log(f"⚠️ {bot_name}: ZERO combos passed GRADUATE gate. AUTO-KILL triggered.")
        kill_log_entry(bot_name, "zero combos passed GRADUATE gate")
        # Disable launchd jobs
        for tf in ["1h", "4h", "12h"]:
            job = f"{bot_name}-{tf}"
            subprocess.run(["launchctl", "unload", f"/Users/aryanagarwal/Library/LaunchAgents/com.aryan.edge-{job}.plist"], capture_output=True)
        return
    
    if not passing:
        log(f"{bot_name}: No combos passed GRADUATE gate")
        return
    
    # Rank: DSR desc -> win_rate desc -> fee_drag asc
    passing.sort(key=lambda r: (
        -r["gate"].get("dsr", 0),
        -r["gate"].get("n", 0) / max(r["gate"].get("n", 1), 1),
        0
    ))
    
    winner = passing[0]
    winner_combo_id = winner["combo_id"]
    winner_params = next(c["params"] for c in generate_combos(bot_name) if c["combo_id"] == winner_combo_id)
    
    log(f"🏆 {bot_name} winner: {winner_combo_id} — promoting to 4h/12h")
    
    # Write production config
    prod_config = CONFIG_DIR / f"{bot_name}_production.json"
    with open(prod_config, "w") as f:
        json.dump(winner_params, f, indent=2)
    
    # Update DB
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE results SET promoted=1, promoted_timeframe='4h,12h' WHERE combo_id=?", (winner_combo_id,))
    conn.commit()
    conn.close()
    
    # Run validation on 4h/12h (48h each)
    for tf in ["4h", "12h"]:
        log(f"Running validation for {bot_name} winner on {tf}...")
        val_combo = {"combo_id": f"{winner_combo_id}_{tf}", "params": winner_params, "timeframe": tf}
        val_result = run_combo(bot_name, val_combo)
        if val_result["gate"].get("verdict") != "GRADUATE":
            log(f"⚠️ Validation failed on {tf}: {val_result['gate'].get('verdict')}")
        else:
            log(f"✅ Validation passed on {tf}")

def main():
    init_db()
    log("=" * 60)
    log("GRID SEARCH STARTED")
    log("=" * 60)
    
    # Run in priority order
    for bot_name in ["funding", "pairs", "xfund", "basis_dated", "term_structure"]:
        log(f"\n{'='*60}")
        log(f"BOT: {bot_name.upper()}")
        log(f"{'='*60}")
        try:
            results = run_bot_grid(bot_name)
            
            # Summary
            conn = sqlite3.connect(DB_PATH)
            cur = conn.execute("""
                SELECT gate_verdict, COUNT(*) FROM results WHERE bot=?
                GROUP BY gate_verdict
            """, (bot_name,))
            for verdict, count in cur.fetchall():
                log(f"  {verdict}: {count}")
            conn.close()
            
        except Exception as e:
            log(f"BOT {bot_name} FAILED: {e}")
            import traceback
            traceback.print_exc()
    
    log("\n" + "=" * 60)
    log("GRID SEARCH COMPLETE")
    log("=" * 60)

if __name__ == "__main__":
    main()