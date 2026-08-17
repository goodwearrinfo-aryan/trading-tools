"""Settings loaded from .env file and environment variables.

Order of precedence (highest wins):
  1. Explicit constructor kwargs
  2. Environment variables
  3. .env file values
  4. Field defaults
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing import Annotated


class Settings(BaseSettings):
    """All runtime configuration. Single source of truth."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Mode ---
    live_trading: bool = False

    # --- Exchange ---
    exchange: str = "binance"
    pairs: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["BTC/USDT", "ETH/USDT"])
    timeframe: str = "15m"
    poll_interval: float = 1.0

    # --- Binance API ---
    binance_api_key: str = ""
    binance_secret: str = ""

    # --- Strategy (indicator params) ---
    rsi_period: int = 14
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    trend_ema: int = 200
    trend_timeframe: str = "1h"

    # --- Risk ---
    risk_per_trade: float = 0.01        # 1% of equity per trade
    max_position_pct: float = 0.25      # max 25% of equity in one position
    max_drawdown: float = 0.10          # halt if drawdown exceeds 10%
    daily_loss_limit: float = 0.03      # halt if daily loss exceeds 3%
    stop_atr_mult: float = 2.0          # stop-loss at 2x ATR
    take_profit_rr: float = 2.0         # take-profit at 2:1 reward/risk

    # --- Sentiment (optional) ---
    sentiment_enabled: bool = False
    anthropic_api_key: str = ""

    # --- Runtime ---
    dashboard_port: int = 8080
    db_path: str = "data/journal.db"
    log_level: str = "INFO"
    log_json: bool = False

    # --- Paper trading ---
    paper_initial_cash: float = 10_000.0
    paper_slippage_pct: float = 0.0002  # 2 bps

    @field_validator("pairs", mode="before")
    @classmethod
    def _split_pairs(cls, v):
        if isinstance(v, str):
            return [p.strip() for p in v.split(",") if p.strip()]
        return v

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, v: str) -> str:
        return v.upper()

    @property
    def mode(self) -> str:
        """'live' if real money, 'paper' otherwise."""
        return "live" if self.live_trading else "paper"

    @property
    def db_path_resolved(self) -> Path:
        p = Path(self.db_path)
        if not p.is_absolute():
            p = Path.cwd() / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton. Tests can call Settings() directly."""
    return Settings()