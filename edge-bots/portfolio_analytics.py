# portfolio_analytics.py - Cross-bot portfolio analytics

import pandas as pd
import numpy as np
from pathlib import Path
from scipy.optimize import minimize

BOT_STATES_BASE = Path("/Users/aryanagarwal/edge-bots-live")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

BOTS = {
    "basis_dated": "basis_dated_state_{tf}.json",
    "term_structure": "term_structure_state_{tf}.json",
    "funding": "funding_state_{tf}.json",
    "pairs": "pairs_state_{tf}.json",
    "xfund": "xfund_state_{tf}.json",
}

TIMEFRAMES = ["30min", "1h", "4h", "12h"]


def load_bot_trades(bot: str, timeframe: str) -> pd.DataFrame:
    fname = f"{bot}_state_{timeframe}.json"
    path = Path("/Users/aryanagarwal/edge-bots-live") / fname
    if not path.exists():
        return pd.DataFrame()
    
    with open(path) as f:
        state = json.load(f)
    
    trades = []
    for trade in state.get("closed", []):
        if bot == "funding":
            sym = trade.get("sym", "").split(":")[0]
        elif bot == "pairs":
            sym = trade.get("pair", "").split("~")[0] + "/USDT"
        elif bot in ["basis_dated", "term_structure", "xfund"]:
            sym = trade.get("ccy", "BTC") + "/USDT"
        else:
            sym = "BTC/USDT"
        
        ts_str = trade.get("ts")
        if not ts_str:
            continue
        try:
            entry_time = pd.Timestamp(trade.get("ts"), tz="UTC")
        except:
            continue
        
        held_h = trade.get("held_h", 1.0)
        trades.append({
            "bot": bot,
            "timeframe": timeframe,
            "symbol": sym,
            "entry_time": entry_time,
            "exit_time": entry_time + pd.Timedelta(hours=trade.get("held_h", 1.0)),
            "pnl": trade.get("pnl", 0),
            "net_apy": trade.get("entry_net_apy", trade.get("exit_net_apy", trade.get("ann_entry", trade.get("ann_exit", 0)))),
        })
    
    if not trades:
        return pd.DataFrame()
    
    df = pd.DataFrame(trades)
    df = df.set_index("entry_time").sort_index()
    return df


def compute_daily_pnl(trades_df: pd.DataFrame) -> pd.Series:
    """Compute daily PnL from trade exits."""
    if trades_df.empty:
        return pd.Series(dtype=float)
    
    # Group by exit date
    trades_df = trades_df.copy()
    trades_df["exit_date"] = trades_df["exit_time"].dt.date
    daily = trades_df.groupby("exit_date")["pnl"].sum()
    return daily


def compute_all_daily_pnl() -> pd.DataFrame:
    """Compute daily PnL for all bots × timeframes."""
    all_daily = {}
    
    for bot, fname_template in BOTS.items():
        for tf in TIMEFRAMES:
            fname = fname_template.format(tf=tf)
            path = Path("/Users/aryanagarwal/edge-bots-live") / fname
            if not path.exists():
                continue
            
            trades_df = load_bot_trades(bot, tf)
            if trades_df.empty:
                continue
            
            daily = compute_daily_pnl(trades_df)
            if not daily.empty:
                key = f"{bot}:{tf}"
                all_daily[key] = daily
    
    if not all_daily:
        return pd.DataFrame()
    
    # Combine into DataFrame
    df = pd.DataFrame(all_daily).fillna(0)
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def compute_correlation_matrix(daily_pnl: pd.DataFrame) -> pd.DataFrame:
    """Compute correlation matrix of daily PnL."""
    if daily_pnl.empty:
        return pd.DataFrame()
    return daily_pnl.corr()


def marginal_sharpe_contribution(daily_pnl: pd.DataFrame) -> pd.DataFrame:
    """Compute marginal Sharpe contribution of each strategy."""
    if daily_pnl.empty:
        return pd.DataFrame()
    
    # Portfolio Sharpe
    portfolio = daily_pnl.sum(axis=1)
    port_sharpe = portfolio.mean() / portfolio.std() if portfolio.std() > 0 else 0
    
    results = []
    for col in daily_pnl.columns:
        # Portfolio without this strategy
        portfolio_without = daily_pnl.drop(columns=[col]).sum(axis=1)
        sharpe_without = portfolio_without.mean() / portfolio_without.std() if portfolio_without.std() > 0 else 0
        
        # Marginal contribution
        marg_contrib = portfolio.mean() / portfolio.std() - sharpe_without if portfolio.std() > 0 else 0
        
        results.append({
            "strategy": col,
            "marginal_sharpe": marg_contrib,
            "standalone_sharpe": daily_pnl[col].mean() / daily_pnl[col].std() if daily_pnl[col].std() > 0 else 0,
        })
    
    return pd.DataFrame(results).set_index("strategy")


def kelly_fraction(win_rate: float, avg_win: float, avg_loss: float) -> float:
    """Kelly criterion fraction."""
    if avg_loss <= 0:
        return 0
    return (win_rate * avg_win - (1 - win_rate) * avg_loss) / avg_win


def compute_kelly_sizing(trades_df: pd.DataFrame) -> pd.DataFrame:
    """Compute Kelly fraction per bot."""
    if trades_df.empty:
        return pd.DataFrame()
    
    results = []
    for (bot, tf), group in trades_df.groupby(["bot", "timeframe"]):
        pnl = group["pnl"]
        wins = (pnl > 0).sum()
        total = len(pnl)
        if total < 10:
            continue
        
        win_rate = wins / total
        avg_win = pnl[pnl > 0].mean() if (pnl > 0).any() else 0
        avg_loss = abs(pnl[pnl < 0].mean()) if (pnl < 0).any() else 0
        
        kelly = kelly_fraction(win_rate, avg_win, avg_loss)
        kelly_capped = min(max(kelly, 0), 0.25)  # Cap at 25%
        
        results.append({
            "bot": "bot",
            "timeframe": "timeframe",
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "kelly_fraction": kelly,
            "kelly_capped": kelly_capped,
        })
    
    return pd.DataFrame(results)


def optimize_allocation(daily_pnl: pd.DataFrame, max_drawdown: float = 0.1) -> Dict[str, float]:
    """Mean-variance optimization with drawdown constraint."""
    if daily_pnl.empty:
        return {}
    
    n = len(daily_pnl.columns)
    if n == 0:
        return {}
    
    mu = daily_pnl.mean().values
    Sigma = daily_pnl.cov().values
    
    # Objective: maximize Sharpe = w^T mu / sqrt(w^T Sigma w)
    # Subject to: sum(w) = 1, w >= 0, max_drawdown <= max_dd
    
    def neg_sharpe(w):
        port_ret = w @ mu
        port_vol = np.sqrt(w @ Sigma @ w)
        return -port_ret / port_vol if port_vol > 0 else 1e6
    
    constraints = [
        {"type": "eq", "fun": lambda w: np.sum(w) - 1},
        {"type": "ineq", "fun": lambda w: w},  # w >= 0
    ]
    
    # Initial guess: equal weight
    w0 = np.ones(len(daily_pnl.columns)) / n
    
    result = minimize(
        neg_sharpe, w0,
        method="SLSQP",
        bounds=[(0, 1)] * n,
        constraints=constraints,
        options={"maxiter": 1000}
    )
    
    if result.success:
        weights = dict(zip(daily_pnl.columns, result.x))
        return {k: v for k, v in weights.items() if v > 0.01}
    return {}


def generate_portfolio_report():
    print("Computing daily PnL...")
    daily_pnl = compute_all_daily_pnl()
    
    if daily_pnl.empty:
        print("No trade data available")
        return
    
    print(f"Daily PnL shape: {daily_pnl.shape}")
    print(f"Date range: {daily_pnl.index.min()} to {daily_pnl.index.max()}")
    
    # Correlation matrix
    print("\n=== Correlation Matrix ===")
    corr = daily_pnl.corr()
    print(corr.round(3).to_string())
    corr.to_csv("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics/correlation_matrix.csv")
    
    # Marginal Sharpe
    print("\n=== Marginal Sharpe Contribution ===")
    marg = marginal_sharpe_contribution(daily_pnl)
    print(marg.to_string())
    marg.to_csv("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics/marginal_sharpe.csv")
    
    # Kelly sizing
    print("\n=== Kelly Sizing ===")
    all_trades = []
    for bot, fname_template in BOTS.items():
        for tf in TIMEFRAMES:
            trades = load_bot_trades(bot, tf)
            if not trades.empty:
                all_trades.append(trades)
    
    if all_trades:
        all_trades_df = pd.concat(all_trades)
        kelly = compute_kelly_sizing(all_trades_df)
        if not kelly.empty:
            print("\n=== Kelly Sizing ===")
            print(kelly.to_string())
            kelly.to_csv("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics/kelly_sizing.csv")
    
    # Optimal allocation
    print("\n=== Optimal Allocation (Mean-Variance) ===")
    alloc = optimize_allocation(daily_pnl)
    if alloc:
        alloc_df = pd.DataFrame([alloc]).T
        alloc_df.columns = ["weight"]
        alloc_df = alloc_df[alloc_df["weight"] > 0.01].sort_values("weight", ascending=False)
        print(alloc_df.to_string())
        pd.DataFrame([alloc]).T.to_csv("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics/optimal_allocation.csv")
    
    # Save daily PnL
    daily_pnl.to_csv("/Users/aryanagarwal/Documents/edge-bots/portfolio_analytics/daily_pnl.csv")
    print("\nReport saved to portfolio_analytics/")


if __name__ == "__main__":
    generate_portfolio_report()
