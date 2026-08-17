# trader

Live crypto trading bot. Watches BTC/USDT and ETH/USDT on Binance via REST polling,
computes RSI + MACD signals on 15-minute candles (filtered by 1-hour trend),
and trades in paper mode by default.

## Quickstart

```bash
# Install deps
uv sync

# Copy env and fill in Binance testnet keys (paper works with empty keys)
cp .env.example .env

# Run in paper mode
uv run python -m src.main

# Dashboard
open http://127.0.0.1:8080

# Tests
uv run pytest -v

# Backtest
uv run python -m src.backtest --days 90
```

## Live trading

Only enable after you've backtested and paper-traded successfully:

```bash
echo "LIVE_TRADING=1" >> .env
```

## Architecture

See `.hermes/plans/2026-06-22_120000-crypto-trader.md`.

| Module            | Purpose                                |
|-------------------|----------------------------------------|
| `src/exchange`    | ccxt adapter, REST polling             |
| `src/data`        | Candle buffer + indicators (RSI/MACD)  |
| `src/strategy`    | Signal generation                      |
| `src/risk`        | Position sizing + drawdown guard       |
| `src/portfolio`   | Balances, positions, P&L               |
| `src/execution`   | Order router (paper or live)           |
| `src/journal`     | SQLite trade log                       |
| `src/dashboard`   | FastAPI web UI                         |
| `src/sentiment`   | Optional LLM news filter               |
| `src/backtest`    | Historical replay engine               |

## Risk warning

This is software. It can lose money. Backtest first, paper-trade second,
live-trade third, and never more than you can afford to lose.