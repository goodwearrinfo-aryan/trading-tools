"""Dashboard tests.

We test the FastAPI app via the in-process test client.
The state is injected (the live loop would populate it in production).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import DashboardState, create_app


@pytest.fixture
def state() -> DashboardState:
    return DashboardState(
        mode="paper",
        pairs=["BTC/USDT", "ETH/USDT"],
        equity=10500.0,
        cash=5500.0,
        positions_value=5000.0,
        realized_pnl=200.0,
        unrealized_pnl=300.0,
        drawdown=0.01,
        last_update=datetime(2026, 6, 22, 12, 0, tzinfo=timezone.utc),
    )


@pytest.fixture
def client(state: DashboardState) -> TestClient:
    app = create_app(state)
    return TestClient(app)


# --- health ----------------------------------------------------------------


def test_health_endpoint(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# --- state -----------------------------------------------------------------


def test_state_endpoint_returns_state(client: TestClient, state: DashboardState):
    r = client.get("/api/state")
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "paper"
    assert data["equity"] == pytest.approx(10500.0)
    assert data["drawdown"] == pytest.approx(0.01)
    assert "BTC/USDT" in data["pairs"]


def test_state_endpoint_has_required_keys(client: TestClient):
    data = client.get("/api/state").json()
    for key in ("mode", "pairs", "equity", "cash", "positions_value",
                "realized_pnl", "unrealized_pnl", "drawdown", "last_update"):
        assert key in data, f"missing {key}"


# --- home ------------------------------------------------------------------


def test_home_returns_html(client: TestClient):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "trader" in r.text.lower()


# --- dashboard state dataclass --------------------------------------------


def test_dashboard_state_defaults():
    s = DashboardState()
    assert s.mode == "paper"
    assert s.pairs == []
    assert s.equity == 0.0