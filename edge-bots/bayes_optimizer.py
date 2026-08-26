# bayes_optimizer.py - Bayesian optimization for next grid round

import json
import numpy as np
import pandas as pd
from pathlib import Path
from typing import Dict, List, Any
from skopt import gp_minimize
from skopt.space import Real, Integer, Categorical
from skopt.utils import use_named_args

GRID_DIR = Path("/Users/aryanagarwal/Documents/edge-bots/grid_runs")
DB_PATH = GRID_DIR / "grid_results.db"
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

# Define search spaces per bot
BOT_SPACES = {
    "basis_dated": {
        "params": {
            "MIN_NET_APY": Real(0.015, 0.05, name="MIN_NET_APY"),
            "MIN_DAYS": Integer(14, 60, name="MIN_DAYS"),
            "MIN_DEPTH": Integer(2000, 10000, name="MIN_DEPTH"),
            "PERSIST_SCANS": Integer(2, 5, name="PERSIST_SCANS"),
        },
        "fixed": {
            "MAX_DAYS": 220,
            "MIN_VOLUME": 25_000_000,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 10,
            "VENUE_FEE": 0.0005,
        }
    },
    "term_structure": {
        "params": {
            "MIN_NET_APY": Real(0.008, 0.025, name="MIN_NET_APY"),
            "MIN_DAYS": Integer(14, 60, name="MIN_DAYS"),
            "MIN_DEPTH": Integer(1500, 10000, name="MIN_DEPTH"),
            "PERSIST_SCANS": Integer(2, 5, name="PERSIST_SCANS"),
            "MAX_OPEN": Integer(6, 12, name="MAX_OPEN"),
        },
        "fixed": {
            "MAX_DAYS": 120,
            "MIN_VOLUME": 25_000_000,
            "NOTIONAL": 100.0,
            "VENUE_FEE": 0.0005,
            "ROLL_BUFFER_DAYS": 14,
        }
    },
    "funding": {
        "params": {
            "ENTER_ANN": Real(0.05, 0.15, name="ENTER_ANN"),
            "MIN_HOLD_H": Integer(24, 168, name="MIN_HOLD_H"),
            "MIN_VOLUME_USD": Real(50_000_000, 200_000_000, name="MIN_VOLUME_USD"),
            "PERSIST_SCANS": Integer(2, 5, name="PERSIST_SCANS"),
        },
        "fixed": {
            "EXIT_ANN": 0.03,
            "MIN_ENTRY_DEPTH": 50000,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 45,
        }
    },
    "pairs": {
        "params": {
            "ENTRY_Z": Real(1.5, 2.5, name="ENTRY_Z"),
            "EXIT_Z": Real(0.3, 0.7, name="EXIT_Z"),
            "STOP_Z": Real(3.0, 5.0, name="STOP_Z"),
            "MIN_HOLD_H": Integer(0, 8, name="MIN_HOLD_H"),
        },
        "fixed": {
            "WINDOW": 240,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 20,
        }
    },
    "xfund": {
        "params": {
            "ENTER_ANN": Real(0.06, 0.15, name="ENTER_ANN"),
            "ENTER_PERSIST": Integer(2, 5, name="ENTER_PERSIST"),
            "MIN_DEPTH": Integer(5000, 25000, name="MIN_DEPTH"),
            "MAX_HOLD_H": Integer(120, 360, name="MAX_HOLD_H"),
        },
        "fixed": {
            "EXIT_ANN": 0.04,
            "NOTIONAL": 100.0,
            "MAX_OPEN": 15,
        }
    },
}


def load_results() -> pd.DataFrame:
    """Load grid search results from SQLite."""
    db_path = Path("/Users/aryanagarwal/Documents/edge-bots/grid_runs/grid_results.db")
    if not Path("/Users/aryanagarwal/Documents/edge-bots/grid_runs/grid_results.db").exists():
        return pd.DataFrame()
    
    import sqlite3
    conn = sqlite3.connect("/Users/aryanagarwal/Documents/edge-bots/grid_runs/grid_results.db")
    df = pd.read_sql_query("SELECT * FROM results", conn)
    conn.close()
    return df


def objective_function(bot_name: str, params: Dict[str, Any]) -> float:
    """Objective function for Bayesian optimization.
    Returns negative Sharpe * sqrt(n_trades/30) to maximize risk-adjusted return with trade count.
    """
    # Load historical results for this bot
    df = load_results()
    if df.empty:
        return 0.0
    
    bot_df = df[(df["bot"] == bot_name) & (df["status"] == "completed")]
    if bot_df.empty:
        return 0.0
    
    # Find similar historical combos
    param_cols = [c for c in df.columns if c.startswith("param_")]
    if not param_cols:
        return 0.0
    
    # Find nearest neighbor in param space
    historical_params = bot_df[["combo_id"] + [c for c in param_cols if c in bot_df.columns]].dropna()
    if historical_params.empty:
        return 0.0
    
    # Simple nearest neighbor
    target = np.array([params.get(c.replace("param_", ""), 0) for c in param_cols if c in bot_df.columns])
    hist_params = historical_params[[c for c in param_cols if c in bot_df.columns]].values
    
    if len(hist_params) == 0:
        return 0.0
    
    distances = np.linalg.norm(hist_params - target, axis=1)
    nearest_idx = np.argmin(distances)
    
    # Return negative Sharpe * sqrt(n_trades/30) as objective (minimize)
    best_combo = bot_df.iloc[nearest_idx]
    sharpe = best_combo.get("sharpe", 0)
    n_trades = best_combo.get("n_trades", 0)
    
    if sharpe <= 0:
        return 1.0  # Penalize negative Sharpe
    
    return -sharpe * np.sqrt(max(n_trades, 1) / 30)


def optimize_bot(bot_name: str, n_calls: int = 50, n_initial: int = 10) -> Dict[str, Any]:
    """Run Bayesian optimization for a single bot."""
    if bot_name not in BOT_SPACES:
        raise ValueError(f"Unknown bot: {bot_name}")
    
    space_config = BOT_SPACES[bot_name]
    param_names = list(space_config["params"].keys())
    space = list(space_config["params"].values())
    
    @use_named_args(space)
    def objective(**params):
        return objective_function(bot_name, params)
    
    print(f"Running Bayesian optimization for {bot_name}...")
    print(f"  Parameters: {param_names}")
    print(f"  Calls: {n_calls}, Initial: {10}")
    
    result = gp_minimize(
        objective,
        space,
        n_calls=n_calls,
        n_initial_points=10,
        acq_func="EI",
        random_state=42,
        noise=0.01,
    )
    
    # Extract best params
    best_params = dict(zip(param_names, result.x))
    
    # Merge with fixed params
    full_params = {**space_config["fixed"], **best_params}
    
    # Generate combo IDs for each timeframe
    timeframes = ["1h", "4h", "12h", "30min"]
    combos = []
    for tf in timeframes:
        combo_id = f"{bot_name}_{tf}_" + "_".join(f"{k}{v}" for k, v in sorted(best_params.items()))
        combos.append({
            "bot": bot_name,
            "timeframe": tf,
            "combo_id": combo_id,
            "params": full_params,
        })
    
    # Save next round config
    output = {
        "bot": bot_name,
        "best_params": best_params,
        "best_score": -result.fun,
        "all_params": full_params,
        "combos": combos,
        "optimization_history": [
            {"params": dict(zip(param_names, x)), "score": -y} 
            for x, y in zip(result.x_iters, result.func_vals)
        ],
    }
    
    out_file = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis") / f"bayes_opt_{bot_name}.json"
    with open(out_file, "w") as f:
        json.dump(output, f, indent=2, default=str)
    
    print(f"  Best score: {-result.fun:.4f}")
    print(f"  Best params: {best_params}")
    print(f"  Saved to {out_file}")
    
    return output


def run_all_bots(bot_names: List[str] = None, n_calls: int = 50):
    """Run Bayesian optimization for multiple bots."""
    if bot_names is None:
        bot_names = list(BOT_SPACES.keys())
    
    results = {}
    for bot in bot_names:
        try:
            result = optimize_bot(bot, n_calls=n_calls)
            results[bot] = result
        except Exception as e:
            print(f"Error optimizing {bot}: {e}")
            results[bot] = {"error": str(e)}
    
    # Save summary
    summary = {
        "timestamp": pd.Timestamp.now().isoformat(),
        "results": results,
    }
    
    out_file = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis") / "bayes_opt_summary.json"
    with open(out_file, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    
    print(f"\nSaved summary to {out_file}")
    return results


def generate_next_round_configs(results: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Generate grid_runner compatible configs from BayesOpt results."""
    all_combos = []
    for bot, result in results.items():
        if "error" in result:
            continue
        for combo in result.get("combos", []):
            # Create grid config file
            config = {
                "bot": combo["bot"],
                "timeframe": combo["timeframe"],
                "combo_id": combo["combo_id"],
                "params": combo["params"],
            }
            all_combos.append(config)
    
    # Save as JSONL for grid_runner
    out_file = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis") / "next_round_combos.jsonl"
    with open(out_file, "w") as f:
        for combo in all_combos:
            f.write(json.dumps(combo) + "\n")
    
    print(f"Generated {len(all_combos)} combo configs for next round")
    return all_combos


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        bots = sys.argv[1:]
    else:
        bots = None
    
    print("Running Bayesian optimization for next grid round...")
    results = run_all_bots(bots)
    
    print("\nGenerating next round configs...")
    generate_next_round_configs(results)
    
    print("\nDone. Next round configs saved to grid_analysis/next_round_combos.jsonl")
