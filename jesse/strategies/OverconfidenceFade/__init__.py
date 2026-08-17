"""
OverconfidenceFade — Jesse strategy
=====================================
Thesis: Fade overconfident crowd momentum on crypto.
        When RSI > 75 (overbought) AND price > BB upper band (crowd too bullish),
        SHORT — crowd is overpricing the upside, mean-reversion expected.

This mirrors the Polymarket truefade leg:
  truefade buys NO when the market prices YES too high (crowd overconfident).
  This strategy does the same on price: short when crowd is over-optimistic.

Signals:
  - RSI(14) > 75 (overbought)
  - Close above Bollinger upper band (3σ) — crowd chasing too hard
  - Volume spike confirms (vol > 1.5x 20-day avg — capitulation buying)
  - TP: +6% from entry (short — price drops 6%)
  - SL: +4% from entry (stop if crowd keeps pushing)
  - Max hold: 7 days (short-term mean reversion only)

Exchange: Binance Futures (BTC-USDT perpetual)
Timeframe: 4H
"""

from jesse.strategies import Strategy
import jesse.indicators as ta
from jesse import utils


class OverconfidenceFade(Strategy):

    @property
    def hp(self):
        return {
            "rsi_period":      14,
            "rsi_overbought":  75,
            "bb_period":       20,
            "bb_dev":          3.0,     # 3σ upper band — real crowd euphoria
            "vol_mult":        1.5,     # volume must be 1.5x baseline
            "take_profit_pct": 0.06,
            "stop_loss_pct":   0.04,
            "max_hold_candles": 42,     # 7 days × 6 4H candles
        }

    @property
    def rsi(self):
        return ta.rsi(self.candles, period=self.hp["rsi_period"])

    @property
    def bb(self):
        return ta.bollinger_bands(self.candles,
                                   period=self.hp["bb_period"],
                                   devUp=self.hp["bb_dev"],
                                   devDn=self.hp["bb_dev"])

    @property
    def volume_sma(self):
        return ta.sma(self.candles[:, 5], period=20)   # col 5 = volume

    @property
    def current_volume(self):
        return self.candles[-1, 5]

    # ── Entry ─────────────────────────────────────────────────────────────────
    def should_long(self) -> bool:
        return False   # no longs — we only fade overconfidence

    def should_short(self) -> bool:
        upper = self.bb[2]   # [lower, mid, upper]
        rsi_hot   = self.rsi > self.hp["rsi_overbought"]
        above_bb  = self.close > upper
        vol_spike = self.current_volume > self.volume_sma * self.hp["vol_mult"]
        return rsi_hot and above_bb and vol_spike

    def should_cancel_entry(self) -> bool:
        # Cancel if RSI already cooling before fill
        return self.rsi < 65

    # ── Position sizing ───────────────────────────────────────────────────────
    def go_short(self):
        entry = self.price
        stop  = entry * (1 + self.hp["stop_loss_pct"])
        tp    = entry * (1 - self.hp["take_profit_pct"])
        qty   = utils.risk_to_qty(
            self.capital, 1.5,
            entry, stop,
            fee_rate=self.fee_rate
        )
        self.sell        = qty, entry
        self.stop_loss   = qty, stop
        self.take_profit = qty, tp

    def go_long(self):
        pass

    # ── Exit ──────────────────────────────────────────────────────────────────
    def update_position(self):
        if self.is_short:
            # Time-based exit
            if self.position.strategy.current_candle_index - self.position.opened_at > self.hp["max_hold_candles"]:
                self.liquidate()
                return
            # RSI cooled — thesis played out, book the profit
            if self.rsi < 55 and self.position.pnl_percentage > 2:
                self.liquidate()

    def on_open_position(self, order) -> None:
        pass

    def on_close_position(self, order) -> None:
        pass

    def filters(self):
        return []

    def hyperparameters(self):
        return [
            {"name": "rsi_overbought",  "type": int,   "min": 68,   "max": 82,   "default": 75},
            {"name": "bb_dev",          "type": float, "min": 2.0,  "max": 3.5,  "default": 3.0},
            {"name": "take_profit_pct", "type": float, "min": 0.04, "max": 0.12, "default": 0.06},
            {"name": "stop_loss_pct",   "type": float, "min": 0.02, "max": 0.07, "default": 0.04},
        ]
