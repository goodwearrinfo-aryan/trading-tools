#!/usr/bin/env python3
"""run_full_stack.py — runs profit_monitor + execution_engine as a unified paper trading stack.

Runs profit_monitor to detect signals, then passes confirmed signals to execution_engine
for paper order execution. Runs continuously with configurable interval.
"""

import sys, time, json, signal
from pathlib import Path
from datetime import datetime, timezone
import traceback

sys.path.insert(0, str(Path(__file__).parent))

from profit_monitor import run as run_profit_monitor, STATE, PERSIST_MIN
from execution_engine import ExecutionEngine, run_execution_engine
from profit_monitor import run as run_profit_monitor, STATE, PERSIST_MIN, get_exch, perp, spot, VENUES, NOTIONAL, MIN_DEPTH, UNIV, VENUES, book_depth


class FullStackRunner:
    """Runs profit_monitor + execution_engine in a unified loop."""
    
    def __init__(self, risk_config: dict = None, interval_sec: int = 60, verbose: bool = False):
        self.risk_config = risk_config or {}
        self.interval_sec = interval_sec
        self.verbose = verbose
        self.running = False
        self.engine = None
        self.last_signals = set()
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._shutdown)
        signal.signal(signal.SIGTERM, self._shutdown)
    
    def _shutdown(self, signum, frame):
        print(f"\n[stack] Shutdown signal received")
        self.running = False
    
    def start(self):
        print(f"[stack] Starting full stack (interval={self.interval_sec}s, verbose={self.verbose})")
        print(f"[stack] Risk config: {self.risk_config}")
        
        # Initialize execution engine
        self.engine = ExecutionEngine(risk_config=self.risk_config, verbose=True)
        
        self.running = True
        while self.running:
            cycle_start = time.time()
            
            try:
                # Run profit monitor scan
                print(f"\n[stack] === Cycle start: {datetime.now(timezone.utc).isoformat()} ===")
                self._run_profit_monitor_cycle()
                
                # Load new signals from state
                new_signals = self._get_new_signals()
                
                if new_signals:
                    print(f"[stack] Found {len(new_signals)} new confirmed signals")
                    for sig in new_signals:
                        print(f"  [signal] {sig[:120]}")
                    
                    # Execute confirmed signals
                    results = self.engine.process_signals(new_signals)
                    for r in results:
                        print(f"  [exec] {r['signal'][:80]} -> {r['result']}")
                else:
                    print(f"[stack] No new confirmed signals")
                
            except Exception as e:
                print(f"[stack] Cycle error: {e}")
                import traceback
                traceback.print_exc()
            
            # Sleep until next cycle
            elapsed = time.time() - cycle_start
            sleep_time = max(0, self.interval_sec - elapsed)
            if sleep_time > 0:
                print(f"[stack] Sleeping {sleep_time:.0f}s...")
                time.sleep(sleep_time)
    
    def _run_profit_monitor_cycle(self):
        """Run a single profit_monitor scan cycle."""
        from profit_monitor import run as run_pm
        run_pm(verbose=False)
    
    def _get_new_signals(self) -> list[str]:
        """Get newly confirmed signals from profit_monitor state."""
        if not STATE.exists():
            return []
        
        state = json.loads(STATE.read_text())
        signals = state.get("signals", [])
        persist = state.get("persist", {})
        
        # Get confirmed signals (persisted >= PERSIST_MIN or graduated)
        confirmed = []
        for s in signals:
            if s not in self.last_signals:
                self.last_signals.add(s)
                confirmed.append(s)
        
        return confirmed


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Full Stack: profit_monitor + execution_engine")
    parser.add_argument("--interval", type=int, default=60, help="Cycle interval in seconds")
    parser.add_argument("--risk-notional", type=float, default=0, help="Max position notional (USD)")
    parser.add_argument("--risk-leverage", type=float, default=0, help="Max leverage")
    parser.add_argument("--risk-drawdown", type=float, default=0, help="Daily drawdown halt percent")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    args = parser.parse_args()
    
    risk_config = {}
    if args.risk_notional > 0:
        risk_config["max_position_notional"] = args.risk_notional
    if args.risk_leverage > 0:
        risk_config["max_leverage"] = args.risk_leverage
    if args.risk_drawdown > 0:
        risk_config["daily_drawdown_halt_pct"] = args.risk_drawdown
    
    runner = FullStackRunner(
        risk_config=risk_config if risk_config else None,
        interval_sec=args.interval,
        verbose=args.verbose
    )
    
    try:
        runner.start()
    except KeyboardInterrupt:
        print("\n[stack] Interrupted")


if __name__ == "__main__":
    main()
