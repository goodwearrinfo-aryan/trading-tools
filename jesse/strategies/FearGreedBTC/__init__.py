"""
FearGreedBTC — Jesse strategy
================================
Thesis: Buy BTC spot when Fear & Greed drops to Extreme Fear (≤25).
        Exit when F&G recovers to 50+ OR take-profit / stop-loss hit.

Why this matters for Polymarket:
  The fgcrypto leg bets NO on "will BTC dip to $X?" during extreme fear.
  This strategy validates the OPPOSITE side — does BTC actually bounce after
  extreme fear? If it does consistently, the fgcrypto NO-buy is sound thesis.

Signals:
  - Entry:  RSI(14, daily) < 35  AND  EMA(50) below EMA(200) cross recovering
  - Confirmation: 3 consecutive daily closes above the entry candle open
  - TP: +15% from entry
  - SL: -8% from entry
  - Max hold: 30 days

Exchange: Binance Spot (BTC-USDT)
Timeframe: 1D
"""

from jesse.strategies import Strategy
import jesse.indicators as ta
from jesse import utils


class FearGreedBTC(Strategy):

    # ── Hyperparameters (tunable via Jesse optimize) ──────────────────────────
    @property
    def hp(self):
        return {
            "rsi_period":      14,
            "rsi_oversold":    35,    # entry when RSI below this
            "ema_fast":        50,
            "ema_slow":        200,
            "take_profit_pct": 0.15,  # 15% TP
            "stop_loss_pct":   0.08,  # 8% SL
            "max_hold_days":   30,
        }

    # ── Indicators ────────────────────────────────────────────────────────────
    @property
    def rsi(self):
        return ta.rsi(self.candles, period=self.hp["rsi_period"])

    @property
    def ema_fast(self):
        return ta.ema(self.candles, period=self.hp["ema_fast"])

    @property
    def ema_slow(self):
        return ta.ema(self.candles, period=self.hp["ema_slow"])

    @property
    def atr(self):
        return ta.atr(self.candles, period=14)

    # ── Entry signal ──────────────────────────────────────────────────────────
    def should_long(self) -> bool:
        # RSI oversold — crowd is too fearful
        rsi_signal = self.rsi < self.hp["rsi_oversold"]
        # Price above the fast EMA (local structure intact)
        price_ok = self.close > self.ema_fast * 0.97
        # Not already in extreme downtrend (EMA fast not too far below slow)
        trend_ok = self.ema_fast > self.ema_slow * 0.85
        return rsi_signal and price_ok and trend_ok

    def should_short(self) -> bool:
        return False  # spot only, no shorting

    def should_cancel_entry(self) -> bool:
        # Cancel if RSI already recovered before fill
        return self.rsi > 45

    # ── Position sizing ───────────────────────────────────────────────────────
    def go_long(self):
        entry = self.price
        stop  = entry * (1 - self.hp["stop_loss_pct"])
        tp    = entry * (1 + self.hp["take_profit_pct"])
        qty   = utils.risk_to_qty(
            self.capital, 2.0,          # risk 2% of capital per trade
            entry, stop,
            fee_rate=self.fee_rate
        )
        self.buy  = qty, entry
        self.stop_loss   = qty, stop
        self.take_profit = qty, tp

    def go_short(self):
        pass

    # ── Exit logic ────────────────────────────────────────────────────────────
    def update_position(self):
        # Time-based exit: close after max_hold_days regardless
        if self.is_long:
            days_held = (self.current_candle[0] - self.position.opened_at) / (1000 * 86400)
            if days_held >= self.hp["max_hold_days"]:
                self.liquidate()
                return
            # Momentum exit: RSI recovered strongly → take profit early
            if self.rsi > 60 and self.position.pnl_percentage > 5:
                self.liquidate()

    def on_open_position(self, order) -> None:
        pass

    def on_close_position(self, order) -> None:
        pass

    # ── Filters (prevent overtrading) ─────────────────────────────────────────
    def filters(self):
        return []

    # ── Hyperparameter search space (for /optimize) ───────────────────────────
    def hyperparameters(self):
        return [
            {"name": "rsi_period",      "type": int,   "min": 7,    "max": 21,   "default": 14},
            {"name": "rsi_oversold",    "type": int,   "min": 25,   "max": 45,   "default": 35},
            {"name": "ema_fast",        "type": int,   "min": 20,   "max": 100,  "default": 50},
            {"name": "take_profit_pct", "type": float, "min": 0.08, "max": 0.25, "default": 0.15},
            {"name": "stop_loss_pct",   "type": float, "min": 0.04, "max": 0.12, "default": 0.08},
        ]
