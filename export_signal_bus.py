#!/usr/bin/env python3
"""Export signal bus JSON files to partitioned parquet for ML pipeline."""

import json
import pandas as pd
from pathlib import Path
import re

SIGNAL_DIR = Path("/Users/aryanagarwal/Documents/edge-bots/shared/signals")
OUT_DIR = Path("/Users/aryanagarwal/Documents/edge-bots/ml_data")
OUT_DIR.mkdir(exist_ok=True)

SIGNAL_TYPES = ["basis", "funding_rate", "cross_venue_spread", "correlation", "hedge_signal"]


def parse_filename(fname: Path) -> dict:
    """Parse signal filename: {source}_{type}_{timestamp}.json"""
    stem = fname.stem
    match = re.match(r'^(.+)_(.+)_(\d+)$', stem)
    if match:
        source, sig_type, ts_ms = match.groups()
        return {"source": source, "signal_type": sig_type, "ts_ms": int(ts_ms)}
    return None


def load_json_robust(filepath: Path):
    """Load JSON, handling concatenated objects."""
    try:
        with open(filepath) as f:
            content = f.read().strip()
        # Try single JSON first
        try:
            return [json.loads(content)]
        except json.JSONDecodeError:
            # Try to split concatenated objects
            objects = []
            decoder = json.JSONDecoder()
            idx = 0
            while idx < len(content):
                try:
                    obj, end = decoder.raw_decode(content[idx:])
                    objects.append(obj)
                    idx += end
                    # Skip whitespace
                    while idx < len(content) and content[idx].isspace():
                        idx += 1
                except json.JSONDecodeError:
                    break
            return objects
    except Exception as e:
        print(f"Error reading {filepath}: {e}")
    return []


def load_signals(signal_type: str, days: int = 30) -> pd.DataFrame:
    """Load all signals of a given type from JSON files."""
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)
    rows = []
    
    for f in SIGNAL_DIR.glob(f"*_{signal_type}_*.json"):
        try:
            meta = parse_filename(f)
            if meta is None or meta["signal_type"] != signal_type:
                continue
            ts = pd.Timestamp(meta["ts_ms"], unit="ms", tz="UTC")
            if ts < cutoff:
                continue
            
            objects = load_json_robust(f)
            for data in objects:
                payload = data.get("payload", {})
                row = {
                    "timestamp": ts,
                    "source": data.get("source"),
                    "signal_type": data.get("signal_type"),
                    "timeframe": data.get("timeframe", "1h"),
                    "venue": data.get("venue", "all"),
                }
                row.update(payload)
                rows.append(row)
        except Exception as e:
            print(f"Error loading {f}: {e}")
    
    if not rows:
        return pd.DataFrame()
    
    df = pd.DataFrame(rows)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df


def write_partitioned(df: pd.DataFrame, signal_type: str):
    """Write DataFrame partitioned by date (YYYY-MM-DD)."""
    if df.empty:
        print(f"  No data for {signal_type}")
        return
    
    df["date"] = df["timestamp"].dt.strftime("%Y-%m-%d")
    
    for date, group in df.groupby("date"):
        part_dir = OUT_DIR / f"date={date}"
        part_dir.mkdir(exist_ok=True)
        out_file = part_dir / f"{signal_type}.parquet"
        
        group.drop(columns=["date"]).to_parquet(out_file, index=False)
        print(f"  {signal_type} {date}: {len(group)} rows → {out_file}")


def main(days: int = 30):
    print(f"Exporting signal bus data (last {days} days)...")
    print(f"Source: {SIGNAL_DIR}")
    print(f"Output: {OUT_DIR}")
    
    for sig_type in SIGNAL_TYPES:
        print(f"\nProcessing {sig_type}...")
        df = load_signals(sig_type, days)
        write_partitioned(df, sig_type)
    
    print("\nDone.")


if __name__ == "__main__":
    import sys
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    main(days)
