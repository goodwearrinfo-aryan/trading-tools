# grid_analyzer.py - Grid search results analysis

import sqlite3
import pandas as pd
import numpy as np
from pathlib import Path
from sklearn.ensemble import RandomForestRegressor

GRID_DIR = Path("/Users/aryanagarwal/Documents/edge-bots/grid_runs")
DB_PATH = GRID_DIR / "grid_results.db"
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)


def load_results() -> pd.DataFrame:
    """Load grid search results from SQLite."""
    if not DB_PATH.exists():
        print("No grid results database found")
        return pd.DataFrame()
    
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM results", conn)
    conn.close()
    return df


def compute_pareto_frontier(df: pd.DataFrame) -> pd.DataFrame:
    """Compute Pareto frontier: max Sharpe for each max_drawdown level."""
    if df.empty:
        return pd.DataFrame()
    
    # Filter completed runs
    completed = df[df["status"] == "completed"].copy()
    if completed.empty:
        return pd.DataFrame()
    
    # Pareto: not dominated (no other combo has both higher sharpe AND lower max_dd)
    pareto = []
    for _, row in completed.iterrows():
        dominated = completed[
            (completed["sharpe"] >= row["sharpe"]) & 
            (completed["max_drawdown"] <= row["max_drawdown"]) &
            ((completed["sharpe"] > row["sharpe"]) | (completed["max_drawdown"] < row["max_drawdown"]))
        ]
        if len(dominated) == 0:
            pareto.append(row)
    
    return pd.DataFrame(pareto).sort_values("sharpe", ascending=False)


def analyze_param_sensitivity(df: pd.DataFrame) -> pd.DataFrame:
    """Random forest feature importance on Sharpe."""
    completed = df[df["status"] == "completed"].copy()
    if completed.empty:
        return pd.DataFrame()
    
    # Extract param columns
    param_cols = [c for c in completed.columns if c.startswith("param_")]
    if not param_cols:
        return pd.DataFrame()
    
    X = completed[param_cols].fillna(0)
    y = completed["sharpe"]
    
    rf = RandomForestRegressor(n_estimators=200, random_state=42, n_jobs=-1)
    rf.fit(X, y)
    
    importance = pd.DataFrame({
        "parameter": param_cols,
        "importance": rf.feature_importances_
    }).sort_values("importance", ascending=False)
    
    return importance


def analyze_regime_robustness(df: pd.DataFrame, regime_path: str = "/Users/aryanagarwal/Documents/edge-bots/regime_backtest/regime_performance.parquet") -> pd.DataFrame:
    """Analyze Sharpe per regime for each combo."""
    if not Path(regime_path).exists():
        return pd.DataFrame()
    
    regime_df = pd.read_parquet(regime_path)
    if regime_df.empty:
        return pd.DataFrame()
    
    # For each combo, compute Sharpe per regime
    # This requires linking grid results to regime backtest results
    # For now, return regime summary stats
    return regime_df.groupby(["bot", "regime"]).agg(
        n_combos=("n_trades", "count"),
        total_trades=("n_trades", "sum"),
        avg_win_rate=("win_rate", "mean"),
        avg_sharpe=("sharpe", "mean"),
        total_pnl=("total_pnl", "sum"),
    ).round(4)


def analyze_oos_performance(df: pd.DataFrame) -> pd.DataFrame:
    """Out-of-sample performance: first 24h vs last 24h."""
    completed = df[df["status"] == "completed"].copy()
    if completed.empty or "started_at" not in completed.columns:
        return pd.DataFrame()
    
    completed["started_at"] = pd.to_datetime(completed["started_at"])
    completed = completed.sort_values("started_at")
    
    # Split at midpoint
    mid_time = completed["started_at"].median()
    train = completed[completed["started_at"] <= mid_time]
    test = completed[completed["started_at"] > mid_time]
    
    if train.empty or test.empty:
        return pd.DataFrame()
    
    # Compare param performance
    param_cols = [c for c in completed.columns if c.startswith("param_")]
    
    results = []
    for col in param_cols:
        for val in train[col].unique():
            train_subset = train[train[col] == val]
            test_subset = test[test[col] == val]
            if len(train_subset) > 5 and len(test_subset) > 5:
                train_sharpe = train_subset["sharpe"].mean()
                test_sharpe = test_subset["sharpe"].mean()
                results.append({
                    "parameter": col,
                    "value": val,
                    "train_sharpe": train_sharpe,
                    "test_sharpe": test_sharpe,
                    "degradation": (train_sharpe - test_sharpe) / abs(train_sharpe) if train_sharpe != 0 else 0,
                })
    
    return pd.DataFrame(results).sort_values("degradation")


def generate_report(df: pd.DataFrame):
    """Generate comprehensive analysis report."""
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/grid_analysis")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    
    # 1. Overall stats
    total = len(df)
    completed = df[df["status"] == "completed"]
    print(f"Total combos: {total}, Completed: {len(completed)}")
    
    # 2. Pareto frontier
    pareto = compute_pareto_frontier(df)
    if not pareto.empty:
        pareto.to_csv(OUTPUT_BASE / "pareto_frontier.csv", index=False)
        print(f"\nPareto frontier ({len(pareto)} combos):")
        print(pareto[["bot", "timeframe", "combo_id", "sharpe", "max_drawdown", "n_trades", "gate_verdict"]].head(20).to_string())
    
    # 3. Param sensitivity
    sensitivity = analyze_param_sensitivity(df)
    if not sensitivity.empty:
        sensitivity.to_csv(OUTPUT_BASE / "param_sensitivity.csv", index=False)
        print(f"\nParam sensitivity (top 10):")
        print(sensitivity.head(10).to_string())
    
    # 4. Regime robustness
    regime_robust = analyze_regime_robustness(df)
    if not regime_robust.empty:
        regime_robust.to_csv(OUTPUT_BASE / "regime_robustness.csv", index=False)
        print(f"\nRegime robustness:")
        print(regime_robust.to_string())
    
    # 5. OOS performance
    oos = analyze_oos_performance(df)
    if not oos.empty:
        oos.to_csv(OUTPUT_BASE / "oos_performance.csv", index=False)
        print(f"\nOOS degradation (top 10 worst):")
        print(oos.sort_values("degradation", ascending=False).head(10).to_string())
    
    # 6. Best params per bot
    if not completed.empty:
        best_per_bot = completed.loc[completed.groupby("bot")["sharpe"].idxmax()]
        print(f"\nBest params per bot:")
        print(best_per_bot[["bot", "timeframe", "combo_id", "sharpe", "max_drawdown", "n_trades", "gate_verdict"]].to_string())


if __name__ == "__main__":
    df = load_results()
    if not df.empty:
        generate_report(df)
    else:
        print("No grid results found. Run grid_runner.py first.")
