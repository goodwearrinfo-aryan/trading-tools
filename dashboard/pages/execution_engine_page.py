"""Execution Engine monitoring page for dashboard."""
from fastapi import APIRouter, HTTPException
from typing import Dict, Any, List, Optional
import json
from pathlib import Path

router = APIRouter(prefix="/api/execution", tags=["execution"])

# Execution engine state files
EXEC_STATE_FILE = Path(__file__).resolve().parent.parent.parent / "execution_state.json"
POSITIONS_FILE = Path(__file__).resolve().parent.parent.parent / "positions.json"
IDEMPOTENCY_DIR = Path(__file__).resolve().parent.parent.parent / "idempotency_keys"


@router.get("/health", response_model=Dict[str, Any])
async def get_execution_health():
    """Get execution engine health status (OpenAlice-compatible)."""
    try:
        # Try to import execution_engine
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine, create_health_endpoint
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        return create_health_endpoint(engine)
    except Exception as e:
        return {
            "engine": "execution_engine",
            "version": "1.0.0",
            "health": {
                "status": "offline",
                "reach": "down",
                "tier": "trading",
                "consecutiveFailures": 99,
                "lastError": str(e),
                "lastSuccessAt": None,
                "lastFailureAt": None,
                "recovering": False,
                "disabled": False
            },
            "status": {},
            "timestamp": ""
        }


@router.get("/metrics", response_model=Dict[str, Any])
async def get_execution_metrics():
    """Get Prometheus metrics from execution engine."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine, create_metrics_endpoint
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        # Initialize health/metrics components
        _ = engine.get_health()  # This triggers lazy init
        metrics_bytes = create_metrics_endpoint(engine)
        return {"metrics": metrics_bytes.decode('utf-8')}
    except Exception as e:
        return {"metrics": f"# Error: {e}\n"}


@router.get("/status", response_model=Dict[str, Any])
async def get_execution_status():
    """Get comprehensive execution engine status."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        return engine.get_status()
    except Exception as e:
        return {"error": str(e)}


@router.get("/positions", response_model=Dict[str, Any])
async def get_execution_positions():
    """Get all open positions from execution engine."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        all_positions = engine.positions.get_all_positions()
        
        open_positions = []
        for key, pos in all_positions.items():
            if pos.get("qty", 0) != 0:
                open_positions.append({
                    "key": key,
                    "venue": pos.get("venue", ""),
                    "symbol": key.split("|")[1] if "|" in key else key,
                    "channel": pos.get("channel", "unknown"),
                    "side": pos.get("side", "flat"),
                    "qty": pos.get("qty", 0),
                    "avg_price": pos.get("avg_price", 0),
                    "unrealized_pnl": pos.get("unrealized_pnl", 0),
                    "realized_pnl": pos.get("realized_pnl", 0),
                    "orders": pos.get("orders", [])
                })
        
        return {"positions": open_positions, "count": len(open_positions)}
    except Exception as e:
        return {"positions": [], "count": 0, "error": str(e)}


@router.get("/pnl", response_model=Dict[str, Any])
async def get_execution_pnl():
    """Get PnL attribution from execution engine."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        return engine.get_pnl_attribution()
    except Exception as e:
        return {"error": str(e)}


@router.get("/risk", response_model=Dict[str, Any])
async def get_execution_risk():
    """Get risk metrics from execution engine."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        return engine.risk.get_risk_metrics()
    except Exception as e:
        return {"error": str(e)}


@router.post("/recovery", response_model=Dict[str, Any])
async def trigger_recovery():
    """Trigger auto-recovery attempt."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        # Initialize health monitor
        _ = engine.get_health()
        success = await engine.attempt_recovery()
        return {"success": success, "health": engine.get_health()}
    except Exception as e:
        return {"success": False, "error": str(e)}


@router.get("/recovery", response_model=Dict[str, Any])
async def get_recovery_status():
    """Get recovery status."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        return {"recovery_available": True, "health": engine.get_health()}
    except Exception as e:
        return {"recovery_available": False, "error": str(e)}


@router.post("/halt", response_model=Dict[str, Any])
async def trigger_halt():
    """Trigger emergency halt."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        halted = engine.check_and_halt()
        return {"halted": halted, "health": engine.get_health()}
    except Exception as e:
        return {"halted": False, "error": str(e)}


@router.get("/halt", response_model=Dict[str, Any])
async def get_halt_status():
    """Get halt status."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from execution_engine import ExecutionEngine
        
        engine = ExecutionEngine(risk_config={"max_position_notional": 100000}, verbose=False)
        health = engine.get_health()
        return {"halted": health.get("status") == "offline", "health": health}
    except Exception as e:
        return {"halted": False, "error": str(e)}