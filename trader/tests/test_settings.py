"""Settings tests."""
import os
from pathlib import Path

import pytest

from src.config import Settings


def test_defaults():
    s = Settings()
    assert s.live_trading is False
    assert s.exchange == "binance"
    assert s.pairs == ["BTC/USDT", "ETH/USDT"]
    assert s.timeframe == "15m"
    assert s.rsi_period == 14
    assert s.risk_per_trade == 0.01
    assert s.dashboard_port == 8080


def test_pairs_parsed_from_csv_string():
    # pydantic-settings parses comma-separated strings via our validator
    s = Settings(pairs="BTC/USDT,ETH/USDT,SOL/USDT")  # type: ignore[arg-type]
    assert s.pairs == ["BTC/USDT", "ETH/USDT", "SOL/USDT"]


def test_pairs_parsed_from_list():
    s = Settings(pairs=["XRP/USDT", "ADA/USDT"])
    assert s.pairs == ["XRP/USDT", "ADA/USDT"]


def test_mode_property():
    s = Settings(live_trading=False)
    assert s.mode == "paper"
    s2 = Settings(live_trading=True)
    assert s2.mode == "live"


def test_log_level_uppercased():
    s = Settings(log_level="debug")
    assert s.log_level == "DEBUG"


def test_db_path_resolved_creates_parent(tmp_path):
    s = Settings(db_path=str(tmp_path / "sub" / "journal.db"))
    p = s.db_path_resolved
    assert p.parent.exists()
    assert p.name == "journal.db"


def test_env_file_overrides(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LIVE_TRADING=1\nPAIRS=SOL/USDT\n")
    s = Settings(_env_file=str(env_file))
    assert s.live_trading is True
    assert s.pairs == ["SOL/USDT"]


def test_get_settings_is_cached():
    from src.config.settings import get_settings
    a = get_settings()
    b = get_settings()
    assert a is b