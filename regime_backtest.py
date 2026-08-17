# regime_backtest.py - Analyze bot performance per regime, find param overrides
# Reports data gaps when regime labels don't exist for trade dates

import pandas as pd
import numpy as np
from pathlib import Path
import json

REGIME_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels")
BOT_STATES_BASE = Path("/Users/aryanagarwal/edge-bots-live")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_backtest")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "AVAX/USDT", "SUI/USDT", "ADA/USDT", 
           "NEAR/USDT", "LTC/USDT", "AAVE/USDT", "ATOM/USDT", "OP/USDT", "DOGE/USDT",
           "XRP/USDT", "TRX/USDT", "FIL/USDT", "BCH/USDT", "LINK/USDT", "TON/USDT",
           "BNB/USDT", "UNI/USDT", "ARB/USDT", "DOT/USDT", "INJ/USDT", "APT/USDT"]

TIMEFRAMES = ["30min", "1h", "4h", "12h"]

BOTS = {
    "basis_dated": "basis_dated_state_{tf}.json",
    "term_structure": "term_structure_state_{tf}.json",
    "funding": "funding_state_{tf}.json",
    "pairs": "pairs_state_{tf}.json",
    "xfund": "xfund_state_{tf}.json",
}


def load_regime_labels(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True).sort_values("timestamp")
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df["timestamp"] = df["timestamp"].astype("datetime64[ms, UTC]")
    return df


def normalize_funding_symbol(sym: str) -> str:
    if ":" in sym:
        return sym.split(":")[0]
    return sym


def normalize_pairs_symbol(sym: str) -> str:
    if "~" in sym:
        return sym.split("~")[0] + "/USDT"
    return sym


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
            sym = normalize_funding_symbol(trade.get("sym", ""))
        elif bot == "pairs":
            sym = normalize_pairs_symbol(trade.get("pair", ""))
        elif bot == "basis_dated":
            sym = trade.get("ccy", "BTC") + "/USDT"
        elif bot == "term_structure":
            sym = trade.get("ccy", "BTC") + "/USDT"
        elif bot == "xfund":
            sym = trade.get("ccy", "BTC") + "/USDT"
        else:
            sym = "BTC/USDT"
        
        ts_str = trade.get("ts")
        if not ts_str:
            continue
        
        try:
            entry_time = pd.Timestamp(ts_str, tz="UTC")
        except:
            continue
        
        held_h = trade.get("held_h", 1.0)
        trades.append({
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
    df.index = df.index.astype("datetime64[ms, UTC]")
    return df


def load_regime_labels(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/regime_labels") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True).sort_values("timestamp")
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df["timestamp"] = df["timestamp"].astype("datetime64[ms, UTC]")
    return df


def merge_regime_with_trades(trades_df: pd.DataFrame, regime_df: pd.DataFrame) -> pd.DataFrame:
    if trades_df.empty or regime_df.empty:
        return trades_df
    
    regime_df = regime_df.copy()
    regime_df = regime_df.set_index("timestamp").sort_index()
    
    trades_df = trades_df.copy()
    trades_df = trades_df.sort_index()
    
    merged = pd.merge_asof(
        trades_df.sort_index(),
        regime_df[["regime"]].sort_index(),
        left_index=True,
        right_index=True,
        direction="backward",
        tolerance=pd.Timedelta("1h")
    )
    
    return merged


def analyze_regime_performance():
    results = []
    data_gaps = []
    
    for bot, fname_template in BOTS.items():
        print(f"\n=== {bot} ===")
        bot_results = []
        
        for tf in TIMEFRAMES:
            fname = fname_template.format(tf=tf)
            trades_df = load_bot_trades(bot, tf)
            if trades_df.empty:
                continue
            
            symbols_traded = trades_df["symbol"].unique()
            for symbol in symbols_traded:
                regime_df = load_regime_labels(symbol, tf)
                if regime_df.empty:
                    # Check what dates are available in signal panel vs trade dates
                    data_gaps.append({
                        "bot": bot,
                        "timeframe": tf,
                        "symbol": symbol,
                        "issue": "No regime labels exist",
                        "trade_dates": trades_df[trades_df["symbol"]==symbol].index.strftime("%Y-%m-%d").unique().tolist(),
                        "available_regime_dates": []
                    })
                    continue
                
                # Check available regime dates
                available_dates = regime_df["timestamp"].dt.strftime("%Y-%m-%d").unique().tolist()
                
                sym_trades = trades_df[trades_df["symbol"] == symbol].copy()
                if sym_trades.empty:
                    continue
                
                # Check which trade dates have regime data
                trade_dates = sym_trades.index.strftime("%Y-%m-%d").unique()
                available_regime_dates = regime_df["timestamp"].dt.strftime("%Y-%m-%d").unique()
                
                missing_dates = set(trade_dates) - set(available_regime_dates)
                if missing_dates:
                    data_gaps.append({
                        "bot": bot,
                        "timeframe": tf,
                        "symbol": symbol,
                        "issue": "Regime data missing for trade dates",
                        "trade_dates": trade_dates.tolist(),
                        "available_regime_dates": available_regime_dates,
                        "missing_dates": list(missing_dates)
                    })
                    # Only process trades that have regime data
                    sym_trades = sym_trades[sym_trades.index.strftime("%Y-%m-%d").isin(available_regime_dates)]
                    if sym_trades.empty:
                        continue
                
                merged = merge_regime_with_trades(sym_trades, regime_df)
                
                for regime, group in merged.groupby("regime"):
                    if len(group) < 3:
                        continue
                    
                    pnl = group["pnl"]
                    wins = (pnl > 0).sum()
                    total = len(pnl)
                    win_rate = wins / total
                    avg_pnl = pnl.mean()
                    sharpe = pnl.mean() / pnl.std() if pnl.std() > 0 else 0
                    
                    bot_results.append({
                        "bot": bot,
                        "timeframe": tf,
                        "symbol": symbol,
                        "regime": regime,
                        "n_trades": total,
                        "win_rate": win_rate,
                        "avg_pnl": avg_pnl,
                        "total_pnl": pnl.sum(),
                        "sharpe": sharpe,
                    })
            
            if bot_results:
                print(f"  {tf}: {len(bot_results)} regime-symbol combinations")
            results.extend(bot_results)
    
    if not results:
        print("No results - insufficient overlapping trade/regime data")
        if data_gaps:
            print("\n=== DATA GAPS DETECTED ===")
            for gap in data_gaps:
                print(f"  {gap['bot']} {gap['timeframe']} {gap['symbol']}: {gap['issue']}")
                print(f"    Trade dates: {gap['trade_dates']}")
                print(f"    Available regime dates: {gap['available_regime_dates']}")
                if 'missing_dates' in gap:
                    print(f"    Missing dates: {gap['missing_dates']}")
        return
    
    results_df = pd.DataFrame(results)
    
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/regime_backtest")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    results_df.to_parquet(OUTPUT_BASE / "regime_performance.parquet", index=False)
    results_df.to_csv(OUTPUT_BASE / "regime_performance.csv", index=False)
    
    print("\n=== Regime Performance Summary ===")
    summary = results_df.groupby(["bot", "regime"]).agg(
        n_combos=("n_trades", "count"),
        total_trades=("n_trades", "sum"),
        avg_win_rate=("win_rate", "mean"),
        avg_sharpe=("sharpe", "mean"),
        total_pnl=("total_pnl", "sum"),
    ).round(4)
    print(summary.to_string())
    
    find_param_overrides(results_df)
    return results_df


def merge_regime_with_trades(trades_df: pd.DataFrame, regime_df: pd.DataFrame) -> pd.DataFrame:
    if trades_df.empty or regime_df.empty:
        return trades_df
    
    regime_df = regime_df.copy()
    regime_df = regime_df.set_index("timestamp").sort_index()
    
    trades_df = trades_df.copy()
    trades_df = trades_df.sort_index()
    
    merged = pd.merge_asof(
        trades_df.sort_index(),
        regime_df[["regime"]].sort_index(),
        left_index=True,
        right_index=True,
        direction="backward",
        tolerance=pd.Timedelta("1h")
    )
    
    return merged


def find_param_overrides(results_df: pd.DataFrame):
    print("\n=== Regime-Specific Param Recommendations ===")
    
    for bot in ["basis_dated", "term_structure", "funding", "pairs", "xfund"]:
        bot_data = results_df[results_df["bot"] == bot]
        if bot_data.empty:
            continue
        
        print(f"\n{bot}:")
        for regime in bot_data["regime"].unique():
            regime_data = bot_data[bot_data["regime"] == regime]
            if regime_data.empty:
                continue
            
            avg_wr = regime_data["win_rate"].mean()
            avg_sharpe = regime_data["sharpe"].mean()
            total_pnl = regime_data["total_pnl"].sum()
            n = regime_data["n_trades"].sum()
            
            print(f"  {regime}: n={n}, wr={avg_wr:.1%}, sharpe={avg_sharpe:.2f}, pnl={total_pnl:.2f}")
            
            if regime in ["TRENDING_LONG", "BASIS_HIGH"]:
                print(f"    -> Lower MIN_NET_APY, increase MAX_OPEN, lower PERSIST_SCANS")
            elif regime in ["TRENDING_SHORT", "BASIS_LOW"]:
                print(f"    -> Higher MIN_NET_APY, decrease MAX_OPEN, increase PERSIST_SCANS")
            elif regime in ["MEAN_REVERT_LOW", "CORR_MEAN_REVERT"]:
                print(f"    -> Lower ENTRY_Z, tighter EXIT_Z, lower MIN_HOLD_H")
            elif regime in ["CORR_EXTREME_HIGH", "CORR_EXTREME_LOW"]:
                print(f"    -> Increase STOP_Z, reduce MAX_OPEN, wider ENTRY_Z")
            elif regime == "MEAN_REVERT_HIGH":
                print(f"    -> Tighter risk controls, reduce MAX_OPEN")


if __name__ == "__main__":
    analyze_regime_performance()
