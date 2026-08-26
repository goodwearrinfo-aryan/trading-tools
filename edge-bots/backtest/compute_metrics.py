#!/usr/bin/env python3
"""
compute_metrics.py — Step 3: Metrics Calculator
Computes PSR, Sharpe, drawdown, trade statistics, kill thresholds.
"""

import json
import math
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Any, Optional
import pandas as pd
import numpy as np
from scipy.stats import norm

from config import (
    RESULTS_DIR, KILL_THRESHOLDS, CHANNEL_TIER, LOOKBACK_DAYS,
)
from backtest_channels import CHANNEL_PARAMS

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def psr0(returns: pd.Series) -> float:
    """Probabilistic Sharpe Ratio (Bailey et al. 2014) vs zero benchmark."""
    r = returns.dropna()
    n = len(r)
    if n < 10 or r.std() == 0:
        return 0.0
    
    sr = r.mean() / r.std()
    z = (r - r.mean()) / r.std()
    sk = (z ** 3).mean()
    ku = (z ** 4).mean()
    
    denom = math.sqrt(max(1e-9, 1 - sk * sr + ((ku - 1) / 4) * sr * sr))
    if denom == 0:
        return 0.0
    
    psr = norm.cdf(sr * math.sqrt(n - 1) / denom)
    return float(psr)


def compute_max_drawdown(equity: pd.Series) -> Tuple[float, int]:
    """Compute max drawdown and max drawdown duration in bars."""
    if equity.empty:
        return 0.0, 0
    
    cummax = equity.cummax()
    dd = (equity - cummax) / cummax
    max_dd = dd.min()
    
    # Duration
    in_dd = dd < 0
    dd_starts = (~in_dd.shift(1, fill_value=False)) & in_dd
    dd_ends = in_dd.shift(1, fill_value=False) & (~in_dd)
    
    max_duration = 0
    if dd_starts.any():
        start_idx = np.where(dd_starts)[0]
        end_idx = np.where(dd_ends)[0]
        if len(end_idx) < len(start_idx):
            end_idx = np.append(end_idx, len(equity) - 1)
        durations = end_idx - start_idx
        max_duration = int(durations.max()) if len(durations) > 0 else 0
    
    return float(max_dd), max_duration


def compute_metrics(trades_df: pd.DataFrame, equity_df: pd.DataFrame, 
                    channel: str, params: Dict) -> Dict[str, Any]:
    """Compute comprehensive metrics for a channel."""
    
    if equity_df.empty:
        return {
            "channel": channel,
            "status": "no_data",
            "error": "No equity data"
        }
    
    equity_df = equity_df.copy()
    equity_df["timestamp"] = pd.to_datetime(equity_df["timestamp"])
    equity_df = equity_df.sort_values("timestamp").reset_index(drop=True)
    
    # Returns
    equity = equity_df["equity"]
    returns = equity.pct_change().dropna()
    
    # Basic metrics
    total_return = float((equity.iloc[-1] / equity.iloc[0]) - 1) if len(equity) > 1 else 0.0
    
    # Annualized return (assuming 1h bars = 24*365 = 8760 bars/year)
    bars_per_year = 8760
    n_bars = len(returns)
    if n_bars > 1 and returns.std() > 0:
        ann_return = (1 + returns.mean()) ** bars_per_year - 1
        sharpe = returns.mean() / returns.std() * math.sqrt(8760)
        psr = psr0(returns)
    else:
        ann_return = 0.0
        sharpe = 0.0
        psr = 0.0
    
    # Drawdown
    max_dd, max_dd_duration = compute_max_drawdown(equity)
    
    # Trade statistics - compute from equity curve and trades
    total_pnl = float(equity_df["realized_pnl"].iloc[-1]) if "realized_pnl" in equity_df.columns and len(equity_df) > 0 else 0.0
    
    if not trades_df.empty:
        total_trades = len(trades_df[trades_df["is_entry"] == True])  # count entry trades only
        entry_trades = trades_df[trades_df["is_entry"] == True]
        exit_trades = trades_df[trades_df["is_entry"] == False]
        
        # Estimate win/loss from equity curve changes at exit points
        if not exit_trades.empty and "equity" in equity_df.columns:
            # Match exit trades to equity curve
            exit_times = pd.to_datetime(exit_trades["timestamp"])
            equity_ts = pd.to_datetime(equity_df["timestamp"])
            equity_vals = equity_df["equity"].values
            
            # Simple approximation: PnL per trade = equity change at exit
            trade_pnls = []
            for et in exit_times:
                idx = (equity_ts - et).abs().argmin()
                if idx > 0:
                    pnl = equity_vals[idx] - equity_vals[idx - 1]
                    trade_pnls.append(pnl)
            
            if trade_pnls:
                trade_pnls = np.array(trade_pnls)
                win_trades = trade_pnls[trade_pnls > 0]
                loss_trades = trade_pnls[trade_pnls <= 0]
                win_rate = len(win_trades) / len(trade_pnls)
                avg_win = win_trades.mean() if len(win_trades) > 0 else 0
                avg_loss = loss_trades.mean() if len(loss_trades) > 0 else 0
                expectancy = float(np.mean(trade_pnls))
                total_pnl = float(np.sum(trade_pnls))
                gross_profit = float(np.sum(trade_pnls[trade_pnls > 0])) if len(trade_pnls[trade_pnls > 0]) > 0 else 0
                gross_loss = abs(float(np.sum(trade_pnls[trade_pnls <= 0]))) if len(trade_pnls[trade_pnls <= 0]) > 0 else 1e-9
                profit_factor = float(gross_profit / gross_loss) if gross_loss > 0 else 0
                win_rate = float(len(trade_pnls[trade_pnls > 0]) / len(trade_pnls))
                avg_win = float(np.mean(trade_pnls[trade_pnls > 0])) if len(trade_pnls[trade_pnls > 0]) > 0 else 0
                avg_loss = float(np.mean(trade_pnls[trade_pnls <= 0])) if len(trade_pnls[trade_pnls <= 0]) > 0 else 0
                expectancy = float(np.mean(trade_pnls))
            else:
                total_trades = 0
                win_rate = 0
                avg_win = 0
                avg_loss = 0
                expectancy = 0
                total_pnl = 0
                profit_factor = 0
        else:
            total_trades = 0
            win_rate = 0
            avg_win = 0
            avg_loss = 0
            expectancy = 0
            total_pnl = 0
            profit_factor = 0
    else:
        total_trades = 0
        win_rate = 0
        avg_win = 0
        avg_loss = 0
        expectancy = 0
        total_pnl = 0
        profit_factor = 0
    
    # Monthly returns
    if "equity" in equity_df.columns:
        equity_df["month"] = equity_df["timestamp"].dt.to_period("M")
        monthly = equity_df.groupby("month")["equity"].last().pct_change().dropna()
        winning_months = (monthly > 0).mean() if len(monthly) > 0 else 0
    else:
        winning_months = 0
    
    # Tail ratio
    if len(returns) > 20:
        tail_ratio = float(returns.quantile(0.95) / abs(returns.quantile(0.05))) if returns.quantile(0.05) != 0 else 0
    else:
        tail_ratio = 0
    
    # Skew & Kurtosis
    skew = float(returns.skew()) if len(returns) > 2 else 0
    kurtosis = float(returns.kurtosis()) if len(returns) > 3 else 0
    
    # Kill threshold check
    tier = CHANNEL_TIER.get(channel, "exploratory")
    thresholds = KILL_THRESHOLDS.get(tier, KILL_THRESHOLDS["exploratory"])
    
    kill_reasons = []
    if psr < thresholds["psr_min"]:
        kill_reasons.append(f"PSR {psr:.3f} < {thresholds['psr_min']}")
    if sharpe < thresholds["sharpe_min"]:
        kill_reasons.append(f"Sharpe {sharpe:.3f} < {thresholds['sharpe_min']}")
    if total_trades < thresholds["trades_min"]:
        kill_reasons.append(f"Trades {total_trades} < {thresholds['trades_min']}")
    if expectancy < thresholds["expectancy_min"]:
        kill_reasons.append(f"Expectancy {expectancy:.2f} < {thresholds['expectancy_min']}")
    if profit_factor < thresholds["profit_factor_min"]:
        kill_reasons.append(f"Profit Factor {profit_factor:.3f} < {thresholds['profit_factor_min']}")
    if max_dd < thresholds["max_drawdown_max"]:
        kill_reasons.append(f"Max DD {max_dd:.3f} < {thresholds['max_drawdown_max']}")
    if winning_months < thresholds["winning_months_min"]:
        kill_reasons.append(f"Winning months {winning_months:.2f} < {thresholds['winning_months_min']}")
    
    verdict = "SURVIVE" if not kill_reasons else "KILL"
    
    return {
        "channel": channel,
        "tier": tier,
        "status": "complete",
        "total_return": float(total_return),
        "annualized_return": float(ann_return),
        "sharpe": float(sharpe),
        "psr": float(psr),
        "max_drawdown": float(max_dd),
        "max_dd_duration_bars": int(max_dd_duration),
        "total_trades": int(total_trades),
        "win_rate": float(win_rate),
        "avg_win": float(avg_win),
        "avg_loss": float(avg_loss),
        "expectancy": float(expectancy),
        "profit_factor": float(profit_factor),
        "total_pnl": float(total_pnl),
        "winning_months": float(winning_months),
        "tail_ratio": float(tail_ratio),
        "skew": float(skew),
        "kurtosis": float(kurtosis),
        "verdict": verdict,
        "kill_reasons": kill_reasons,
        "thresholds_used": thresholds,
    }


def compute_portfolio_metrics(channel_metrics: Dict[str, Dict]) -> Dict[str, Any]:
    """Compute portfolio-level metrics from channel metrics."""
    survivors = {k: v for k, v in channel_metrics.items() if v.get("verdict") == "SURVIVE"}
    
    if not survivors:
        return {"status": "no_survivors"}
    
    # Equal-weight portfolio
    n = len(survivors)
    
    # Aggregate metrics (simplified)
    total_pnl = sum(v.get("total_pnl", 0) for v in survivors.values())
    avg_sharpe = np.mean([v.get("sharpe", 0) for v in survivors.values()])
    avg_psr = np.mean([v.get("psr", 0) for v in survivors.values()])
    total_trades = sum(v.get("total_trades", 0) for v in survivors.values())
    
    # Kelly-optimal weights (simplified: proportional to Sharpe)
    sharpes = {k: max(v.get("sharpe", 0), 0) for k, v in survivors.items()}
    total_sharpe = sum(sharpes.values())
    if total_sharpe > 0:
        weights = {k: v / total_sharpe for k, v in sharpes.items()}
    else:
        weights = {k: 1.0 / n for k in survivors.keys()}
    
    return {
        "surviving_channels": list(survivors.keys()),
        "n_survivors": len(survivors),
        "total_pnl": float(total_pnl),
        "avg_sharpe": float(avg_sharpe),
        "avg_psr": float(avg_psr),
        "total_trades": int(total_trades),
        "channel_weights": weights,
    }


def main():
    logger.info("Computing metrics for all channels...")
    
    channel_metrics = {}
    
    for channel in ["triangular", "depeg", "xspot", "dated_basis", "funding_arb", 
                      "xfund_live", "basis_dated_live", "graduated"]:
        
        trades_path = RESULTS_DIR / "trades" / f"{channel}.csv"
        equity_path = RESULTS_DIR / "equity" / f"{channel}.csv"
        
        if not equity_path.exists():
            logger.warning(f"No equity data for {channel}")
            channel_metrics[channel] = {"status": "no_data", "error": "No equity file"}
            continue
        
        try:
            equity_df = pd.read_csv(equity_path)
            equity_df["timestamp"] = pd.to_datetime(equity_df["timestamp"])
            
            trades_df = pd.DataFrame()
            if Path(f"{RESULTS_DIR}/trades/{channel}.csv").exists():
                trades_df = pd.read_csv(trades_path)
            
            params = CHANNEL_PARAMS.get(channel, {})
            metrics = compute_metrics(trades_df, equity_df, channel, params)
            channel_metrics[channel] = metrics
            
            logger.info(f"{channel}: {metrics.get('verdict', 'UNKNOWN')} "
                       f"(PSR={metrics.get('psr', 0):.3f}, Sharpe={metrics.get('sharpe', 0):.3f}, "
                       f"Trades={metrics.get('total_trades', 0)})")
            
        except Exception as e:
            logger.error(f"Failed to compute metrics for {channel}: {e}")
            channel_metrics[channel] = {"status": "error", "error": str(e)}
    
    # Portfolio metrics
    portfolio = compute_portfolio_metrics(channel_metrics)
    
    # Save results
    output = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "lookback_days": LOOKBACK_DAYS,
        "channels": channel_metrics,
        "portfolio": portfolio,
    }
    
    out_path = RESULTS_DIR / "metrics" / "summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, indent=2, default=str))
    
    logger.info(f"Metrics saved to {out_path}")
    logger.info(f"Surviving channels: {portfolio.get('surviving_channels', [])}")
    logger.info(f"Channel weights: {portfolio.get('channel_weights', {})}")


if __name__ == "__main__":
    main()