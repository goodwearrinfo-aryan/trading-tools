# signal_ic_analyzer.py - Works with limited data using very short horizons

import pandas as pd
import numpy as np
from pathlib import Path
from scipy.stats import spearmanr

PANEL_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel")
OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_ic")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)

SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "AVAX/USDT", "SUI/USDT", "ADA/USDT", 
           "NEAR/USDT", "LTC/USDT", "AAVE/USDT", "ATOM/USDT", "OP/USDT", "DOGE/USDT",
           "XRP/USDT", "TRX/USDT", "FIL/USDT", "BCH/USDT", "LINK/USDT", "TON/USDT",
           "BNB/USDT", "UNI/USDT", "ARB/USDT", "DOT/USDT", "INJ/USDT", "APT/USDT"]

TIMEFRAMES = ["30min", "1h", "4h", "12h"]

TF_BARS_PER_DAY = {"30min": 48, "1h": 24, "4h": 6, "12h": 2}

OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_ic")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)


def load_panel(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True).sort_values("timestamp")


def compute_ic_ir(signal: pd.Series, target: pd.Series) -> dict:
    df = pd.concat([signal, target], axis=1).dropna()
    if len(df) < 10:  # Lowered threshold for limited data
        return {"ic": np.nan, "hit_rate": np.nan, "p_value": np.nan, "n": len(df)}
    
    sig = df.iloc[:, 0]
    tgt = df.iloc[:, 1]
    
    ic, p = spearmanr(sig, tgt, nan_policy="omit")
    hit = (sig * tgt > 0).mean()
    
    return {"ic": ic, "hit_rate": hit, "p_value": p, "n": len(df)}


def add_basis_targets(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Add forward-looking basis convergence targets with adaptive horizons."""
    out = df.copy()
    
    for col in ["basis_basis", "basis_ann_basis", "basis_days"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    
    if "basis_basis" in out.columns and "basis_days" in out.columns:
        bars_per_day = TF_BARS_PER_DAY.get(timeframe, 24)
        
        # Adaptive horizons based on data length
        n_rows = len(out)
        max_horizon_bars = max(1, n_rows // 3)  # Leave 2/3 for training
        
        # Convert to hours
        bar_hours = 1 / bars_per_day if bars_per_day >= 1 else bars_per_day
        
        for h_bars in [1, 2, 3, 6, 12]:  # In native bars
            if h_bars < max_horizon_bars:
                target_name = f"basis_convergence_{h_bars}b"
                future_basis = out["basis_basis"].shift(-h_bars)
                out[target_name] = future_basis / out["basis_days"].clip(lower=1)
    
    return out


def add_correlation_targets(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    out = df.copy()
    if "correlation_zscore" in out.columns:
        out["correlation_zscore"] = pd.to_numeric(out["correlation_zscore"], errors="coerce")
    
    if "correlation_zscore" in out.columns:
        bars_per_day = TF_BARS_PER_DAY.get(timeframe, 24)
        
        n_rows = len(out)
        max_horizon_bars = max(1, n_rows // 3)
        
        for h_bars in [1, 2, 3, 6]:
            if h_bars < max_horizon_bars:
                target_name = f"zscore_reversion_{h_bars}b"
                future_z = out["correlation_zscore"].shift(-h_bars)
                out[target_name] = -future_z
    
    return out


def compute_ic_ir(signal: pd.Series, target: pd.Series) -> dict:
    df = pd.concat([signal, target], axis=1).dropna()
    if len(df) < 10:
        return {"ic": np.nan, "hit_rate": np.nan, "p_value": np.nan, "n": len(df)}
    
    sig = df.iloc[:, 0]
    tgt = df.iloc[:, 1]
    
    ic, p = spearmanr(sig, tgt, nan_policy="omit")
    hit = (sig * tgt > 0).mean()
    
    return {"ic": ic, "hit_rate": hit, "p_value": p, "n": len(df)}


def load_panel(symbol: str, timeframe: str) -> pd.DataFrame:
    parts = []
    base = Path("/Users/aryanagarwal/Documents/edge-bots/signal_panel") / f"symbol={symbol}" / f"timeframe={timeframe}"
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("date=*")):
        f = d / "data.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True).sort_values("timestamp")


def analyze_basis(symbol: str, timeframe: str) -> list:
    df = load_panel(symbol, timeframe)
    if df.empty or df["basis_basis"].isna().all():
        return []
    
    df = df.dropna(subset=["basis_basis", "basis_days", "basis_ann_basis"])
    if len(df) < 15:
        return []
    
    df = add_basis_targets(df, timeframe)
    
    results = []
    for h_bars in [1, 2, 3, 6]:
        target = f"basis_convergence_{h_bars}b"
        if target not in df.columns:
            continue
        
        for sig_col in ["basis_ann_basis", "basis_days"]:
            if sig_col in df.columns:
                res = compute_ic_ir(df[sig_col], df[target])
                if not np.isnan(res["ic"]):
                    res.update({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "signal": sig_col,
                        "target": target,
                        "horizon_bars": h_bars
                    })
                    results.append(res)
    
    return results


def analyze_correlation(symbol: str, timeframe: str) -> list:
    df = load_panel(symbol, timeframe)
    if df.empty or df["correlation_zscore"].isna().all():
        return []
    
    df = df.dropna(subset=["correlation_zscore"])
    if len(df) < 15:
        return []
    
    df = add_correlation_targets(df, timeframe)
    
    results = []
    for h_bars in [1, 2, 3, 6]:
        target = f"zscore_reversion_{h_bars}b"
        if target not in df.columns:
            continue
        
        res = compute_ic_ir(df["correlation_zscore"], df[target])
        if not np.isnan(res["ic"]):
            res.update({
                "symbol": symbol,
                "timeframe": timeframe,
                "signal": "correlation_zscore",
                "target": target,
                "horizon_bars": h_bars
            })
            results.append(res)
    
    return results


def main():
    print("Running IC/IR analysis with adaptive short horizons...")
    
    all_results = []
    
    # Basis analysis
    print("\n=== Basis Analysis ===")
    for symbol in SYMBOLS:
        for tf in TIMEFRAMES:
            try:
                res = analyze_basis(symbol, tf)
                if res:
                    print(f"  {symbol} {tf}: {len(res)} results")
                all_results.extend(res)
            except Exception as e:
                print(f"Basis Error {symbol} {tf}: {e}")
    
    # Correlation analysis
    print("\n=== Correlation Analysis ===")
    for symbol in SYMBOLS:
        for tf in TIMEFRAMES:
            try:
                res = analyze_correlation(symbol, tf)
                if res:
                    print(f"  {symbol} {tf}: {len(res)} results")
                all_results.extend(res)
            except Exception as e:
                print(f"Corr Error {symbol} {tf}: {e}")
    
    if not all_results:
        print("No results generated")
        return
    
    results_df = pd.DataFrame(all_results)
    
    # Save
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_ic")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    
    out_file = OUTPUT_BASE / "signal_ic_results.parquet"
    results_df.to_parquet(out_file, index=False)
    print(f"\nSaved {len(results_df)} results to {out_file}")
    
    # Print summary
    print("\n=== IC Summary ===")
    valid = results_df.dropna(subset=["ic"])
    if not valid.empty:
        summary = valid.groupby(["signal", "target"]).agg(
            mean_ic=("ic", "mean"),
            mean_hit=("hit_rate", "mean"),
            mean_p=("p_value", "mean"),
            total_n=("n", "sum"),
            count=("ic", "count")
        ).round(4)
        print(summary.to_string())
        
        # Per symbol
        print("\n=== Per Symbol ===")
        for sym in valid["symbol"].unique():
            sym_data = valid[valid["symbol"] == sym]
            if len(sym_data) > 0:
                print(f"\n{sym}:")
                for _, row in sym_data.iterrows():
                    print(f"  {row['signal']} -> {row['target']}: IC={row['ic']:.4f}, hit={row['hit_rate']:.2%}, n={row['n']}")
    else:
        print("No valid IC results")
    
    # Save report
    OUTPUT_BASE = Path("/Users/aryanagarwal/Documents/edge-bots/signal_ic")
    OUTPUT_BASE.mkdir(parents=True, exist_ok=True)
    
    md_file = OUTPUT_BASE / "signal_ic_report.md"
    with open(md_file, "w") as f:
        f.write("# Signal IC/IR Analysis Report (Adaptive Horizons)\n\n")
        f.write(f"Generated: {pd.Timestamp.now()}\n\n")
        if not valid.empty:
            f.write("## Summary\n\n")
            f.write(summary.to_markdown())
        else:
            f.write("No valid results.\n")
    
    results_df.to_csv(OUTPUT_BASE / "signal_ic_results.csv", index=False)


if __name__ == "__main__":
    main()
