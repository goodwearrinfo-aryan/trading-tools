"""
Shared signal bus for cross-bot communication.
Paper-only, keyless, $0 — uses local JSON files as message queue.
"""
import json
import time
import os
from pathlib import Path
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, asdict
from threading import Lock

SIGNAL_DIR = Path(__file__).parent / "signals"
SIGNAL_DIR.mkdir(exist_ok=True)

@dataclass
class Signal:
    source: str
    signal_type: str
    payload: Dict[str, Any]
    timestamp: float
    timeframe: str = "1h"
    venue: str = "all"

class SignalBus:
    _lock = Lock()
    
    @classmethod
    def publish(cls, signal: Signal) -> None:
        with cls._lock:
            fname = SIGNAL_DIR / f"{signal.source}_{signal.signal_type}_{int(signal.timestamp*1000)}.json"
            with open(fname, 'w') as f:
                json.dump(asdict(signal), f)
    
    @classmethod
    def subscribe(cls, signal_type: str, since: float = 0, max_age_sec: int = 3600) -> List[Signal]:
        signals = []
        cutoff = time.time() - max_age_sec
        for fname in sorted(SIGNAL_DIR.glob(f"*_{signal_type}_*.json")):
            try:
                mtime = fname.stat().st_mtime
                if mtime < cutoff:
                    fname.unlink(missing_ok=True)
                    continue
                with open(fname) as f:
                    data = json.load(f)
                if data['timestamp'] >= since:
                    signals.append(Signal(**data))
            except Exception:
                pass
        return signals
    
    @classmethod
    def get_latest(cls, signal_type: str, venue: str = "all") -> Optional[Signal]:
        signals = cls.subscribe(signal_type, max_age_sec=300)
        if venue != "all":
            signals = [s for s in signals if s.venue in (venue, "all")]
        return max(signals, key=lambda s: s.timestamp) if signals else None

# Convenience publishers
def publish_funding_rate(sym: str, venue: str, rate: float, ann_rate: float, timeframe: str = "1h") -> None:
    SignalBus.publish(Signal(
        source="funding_carry",
        signal_type="funding_rate",
        payload={"sym": sym, "venue": venue, "rate": rate, "ann_rate": ann_rate},
        timestamp=time.time(),
        timeframe=timeframe,
        venue=venue
    ))

def publish_basis(sym: str, venue: str, basis: float, ann_basis: float, days_to_expiry: int, timeframe: str = "1h") -> None:
    SignalBus.publish(Signal(
        source="basis_dated",
        signal_type="basis",
        payload={"sym": sym, "venue": venue, "basis": basis, "ann_basis": ann_basis, "days": days_to_expiry},
        timestamp=time.time(),
        timeframe=timeframe,
        venue=venue
    ))

def publish_spread(sym: str, hi_venue: str, lo_venue: str, spread_bps: float, ann_spread: float, timeframe: str = "1h") -> None:
    SignalBus.publish(Signal(
        source="xfund_arb",
        signal_type="cross_venue_spread",
        payload={"sym": sym, "hi": hi_venue, "lo": lo_venue, "spread_bps": spread_bps, "ann_spread": ann_spread},
        timestamp=time.time(),
        timeframe=timeframe,
        venue="cross"
    ))

def publish_correlation(pair: str, zscore: float, correlation: float, timeframe: str = "1h") -> None:
    SignalBus.publish(Signal(
        source="pairs_statarb",
        signal_type="correlation",
        payload={"pair": pair, "zscore": zscore, "correlation": correlation},
        timestamp=time.time(),
        timeframe=timeframe,
        venue="all"
    ))

def publish_hedge_signal(hedge_type: str, primary_leg: str, hedge_leg: str, ratio: float, reason: str) -> None:
    SignalBus.publish(Signal(
        source="hedge_engine",
        signal_type="hedge_signal",
        payload={"hedge_type": hedge_type, "primary": primary_leg, "hedge": hedge_leg, "ratio": ratio, "reason": reason},
        timestamp=time.time(),
        timeframe="1h",
        venue="all"
    ))

# Convenience subscribers
def get_recent_funding_rates(sym: str = None, venue: str = "all", max_age_sec: int = 300) -> List[Signal]:
    signals = SignalBus.subscribe("funding_rate", max_age_sec=max_age_sec)
    if sym:
        signals = [s for s in signals if s.payload.get("sym") == sym]
    if venue != "all":
        signals = [s for s in signals if s.venue in (venue, "all")]
    return signals

def get_recent_basis(sym: str = None, venue: str = "all", max_age_sec: int = 300) -> List[Signal]:
    signals = SignalBus.subscribe("basis", max_age_sec=max_age_sec)
    if sym:
        signals = [s for s in signals if s.payload.get("sym") == sym]
    if venue != "all":
        signals = [s for s in signals if s.venue in (venue, "all")]
    return signals

def get_recent_spreads(sym: str = None, max_age_sec: int = 300) -> List[Signal]:
    signals = SignalBus.subscribe("cross_venue_spread", max_age_sec=max_age_sec)
    if sym:
        signals = [s for s in signals if s.payload.get("sym") == sym]
    return signals

def get_recent_correlations(pair: str = None, max_age_sec: int = 300) -> List[Signal]:
    signals = SignalBus.subscribe("correlation", max_age_sec=max_age_sec)
    if pair:
        signals = [s for s in signals if s.payload.get("pair") == pair]
    return signals

def get_active_hedges(max_age_sec: int = 600) -> List[Signal]:
    return SignalBus.subscribe("hedge_signal", max_age_sec=max_age_sec)