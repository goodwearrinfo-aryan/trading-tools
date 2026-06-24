# edge-bots — non-predictive structural-edge paper bots

Four standalone **paper, keyless, $0** crypto bots, each targeting a NON-PREDICTIVE
structural premium — the only edge family that has ever paid in this project. None of
them forecast price direction (that's the calibrated-coinflip null the futures bot
proved). Each is honest about its own trap, by construction.

| Bot | Edge | Mechanism | The trap it admits |
|---|---|---|---|
| `funding_carry_bot.py` | Funding carry | Delta-neutral perp/spot when annualized funding > 10% | Thin & capacity-bounded; 4 taker fees ≈ 0.20% must be cleared |
| `basis_arb_bot.py` | Cross-venue basis | Buy ask / sell bid across Binance·Bybit·OKX when gap > fees | Lesson 23: gaps are ~1bp on the **executable** book, under the fee wall |
| `vol_vrp_bot.py` | Variance-risk premium | Short vol when Deribit DVOL − realized is rich (hard crash stop) | Naked short-vol = crash trap; durable edge is SKEW-RV (next step) |
| `pairs_statarb_bot.py` | Stat-arb pairs | Fade spread z-score on correlated pairs, dollar-neutral | Cointegration breaks; β/z are in-sample → needs a walk-forward gate |

## Run
```bash
python3 funding_carry_bot.py            # one scan (fetch → signal → paper-book → save)
python3 funding_carry_bot.py --report   # current paper P&L
```
State persists per bot in `*_state.json` (atomic tmp+replace). `edgelib.py` holds the
shared keyless ccxt fetchers + math. Fees are on by default (`E.FEES`); set a bot's
`FEE`/`FEE_RATE` to 0 for a gross sim.

## Honest priors (read before trusting any green number)
- These are **paper hypotheses, not verdicts**. A bot showing profit means *the premium
  showed up in this sample* — not that there's a durable edge.
- Graduation bar is the same as the rest of the project: **n ≥ 30 closed, bootstrap
  CI > 0, beats a control, DSR > 0**. Until then everything is ACCUMULATING.
- The basis bot finding nothing and the pairs bot sitting flat are the **correct** honest
  outputs, not failures — a structural bot that constantly fires is marking to mid.
- Funding & vol will fire more (real premia exist) but are fee/tail-bounded.

Not wired to launchd yet — run manually or schedule a 5-min `StartInterval` per bot
(mirror `com.aryan.futures-bot`). Each scan is a one-shot: load → scan → save → exit.
