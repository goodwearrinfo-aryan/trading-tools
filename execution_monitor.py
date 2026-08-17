# execution_monitor.py - Execution quality monitoring

import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime, timedelta
import json

BOT_STATES_BASE = Path("/Users/aryanagarwal/edge-bots-live")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/execution_monitor")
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
            "fees": trade.get("fees", 0),
            "entry_price": trade.get("spot0", trade.get("pa0", trade.get("pb0", 0))),
            "exit_price": trade.get("exit_spot", trade.get("exit_price", 0)),
            "depth": trade.get("depth", 0),
            "volume": trade.get("vol", 0),
        })
    
    if not trades:
        return pd.DataFrame()
    
    df = pd.DataFrame(trades)
    df = df.set_index("entry_time").sort_index()
    return df


def compute_slippage(trades_df: pd.DataFrame) -> pd.DataFrame:
    """Estimate slippage from entry price vs mid-price at entry time.
    Since we don't have mid-price, use proxy: PnL / (2 * fees) as slippage proxy.
    """
    if trades_df.empty:
        return pd.DataFrame()
    
    results = []
    for (bot, tf, sym), group in trades_df.groupby(["bot", "timeframe", "symbol"]):
        pnl = group["pnl"]
        fees = group["fees"]
        
        # Slippage proxy: negative PnL component not explained by fees
        # This is a rough proxy; real slippage needs mid-price at entry
        gross_pnl = pnl + fees
        slippage_pct = fees / (2 * 10000)  # rough: fees / notional
        
        results.append({
            "bot": group["bot"].iloc[0],
            "timeframe": group["timeframe"].iloc[0],
            "symbol": group["symbol"].iloc[0],
            "avg_slippage_pct": slippage_pct,
            "avg_fee_pct": fees.mean() / 10000,  # fees / notional
            "n_trades": len(group),
        })
    
    return pd.DataFrame(results)


def analyze_maker_taker_ratio(trades_df: pd.DataFrame) -> pd.DataFrame:
    """Analyze maker/taker ratio from trade side.
    This is a placeholder - real analysis needs order data.
    """
    return pd.DataFrame()


def check_execution_alerts(trades_df: pd.DataFrame) -> list:
    """Check for execution quality alerts."""
    alerts = []
    
    if trades_df.empty:
        return alerts
    
    for (bot, tf, sym), group in trades_df.groupby(["bot", "timeframe", "symbol"]):
        n = len(group)
        if n < 5:
            continue
        
        avg_fee_pct = group["fees"].mean() / 10000  # fees / notional
        avg_pnl = group["pnl"].mean()
        
        # Alert: fee drag > 30% of gross PnL
        gross_pnl = group["pnl"].mean() + group["fees"].mean()
        if gross_pnl != 0:
            fee_drag = group["fees"].mean() / abs(gross_pnl)
            if fee_drag > 0.3:
                alerts.append({
                    "type": "HIGH_FEE_DRAG",
                    "bot": bot,
                    "timeframe": "timeframe",
                    "symbol": "symbol",
                    "fee_drag": fee_drag,
                    "message": f"Fee drag {fee_drag:.1%} > 30%"
                })
        
        # Alert: negative expectancy
        if group["pnl"].mean() < 0:
            alerts.append({
                "type": "NEGATIVE_EXPECTANCY",
                "bot": "bot",
                "timeframe": "timeframe",
                "symbol": "symbol",
                "avg_pnl": group["pnl"].mean(),
                "message": f"Avg PnL {group['pnl'].mean():.4f} < 0"
            })
    
    return alerts


def generate_execution_report():
    print("Loading all trades...")
    all_trades = []
    for bot, fname_template in BOTS.items():
        for tf in TIMEFRAMES:
            trades = load_bot_trades(bot, tf)
            if not trades.empty:
                all_trades.append(trades)
    
    if not all_trades:
        print("No trade data available")
        return
    
    all_trades_df = pd.concat(all_trades)
    print(f"Total trades: {len(all_trades_df)}")
    
    # Slippage analysis
    print("\n=== Slippage Analysis ===")
    slippage = compute_slippage(all_trades_df)
    if not slippage.empty:
        print(slippage.to_string())
        slippage.to_csv("/Users/aryanagarwal/Documents/edge-bots/execution_monitor/slippage_analysis.csv", index=False)
    
    # Alerts
    print("\n=== Execution Alerts ===")
    alerts = check_execution_alerts(all_trades_df)
    if alerts:
        for a in alerts:
            print(f"  {a['type']}: {a['message']} (bot={a['bot']}, tf={a['timeframe']}, sym={a['symbol']})")
    else:
        print("No alerts")
    
    # Per-bot summary
    print("\n=== Per-Bot Execution Summary ===")
    for (bot, tf), group in all_trades_df.groupby(["bot", "timeframe"]):
        n = len(group)
        if n < 3:
            continue
        avg_pnl = group["pnl"].mean()
        win_rate = (group["pnl"] > 0).mean()
        avg_fee = group["fees"].mean() / 10000
        print(f"  {bot} {tf}: n={n}, avg_pnl={avg_pnl:.4f}, win_rate={win_rate:.1%}, avg_fee={avg_fee:.4%}")
    
    # Save raw trades for analysis
    all_trades_df.to_csv("/Users/aryanagarwal/Documents/edge-bots/execution_monitor/all_trades.csv", index=False)
    print(f"\nReport saved to execution_monitor/")


if __name__ == "__main__":
    generate_execution_report()
