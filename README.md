# edge-bots — non-predictive structural-edge paper fleet

Standalone **paper, keyless, $0** crypto fleet. Every bot targets a NON-PREDICTIVE
structural premium (you're *paid* a spread, you don't forecast direction) — the only edge
family that has ever paid in this project. The companion research (`strategy_zoo.py`)
proved 120 predictive TA strategies are a calibrated-market null; this fleet is the
honest alternative. Honest by construction: nothing graduates without **n ≥ 30 closed,
bootstrap CI > 0, beats its control, DSR > 0**.

Runs 24/7 as **13 launchd jobs** (`com.aryan.edge-*`). Each script is a one-shot
(load → scan → save → exit); state persists per file in `*_state.json` (atomic
tmp+replace, gitignored). `edgelib.py` = shared keyless ccxt fetchers + math;
`edge_llm.py` = free LLM chain access ($0 metered, never the paid key).

## The 4 bots (scan every 5 min)
| Bot | Edge | The trap it admits |
|---|---|---|
| `funding_carry_bot.py` | delta-neutral perp/spot carry when \|funding\| > 10%/yr | thin/capacity-bound — now **depth-gated** (≥$25k) so it only takes capturable carries; sign-flip exit |
| `basis_arb_bot.py` | cross-venue buy-ask/sell-bid when gap > fees | gaps are ~1bp on the executable book, under the fee wall (finding nothing is correct) |
| `vol_vrp_bot.py` | short vol when Deribit DVOL − realized is rich | naked short-vol = crash trap (hard stop); BTC/ETH only (sole DVOL indices) |
| `pairs_statarb_bot.py` | fade spread z-score on correlated pairs, dollar-neutral | cointegration breaks; β/z in-sample → needs walk-forward |

## Autonomy + integrity layer
| Job | Cadence | Role |
|---|---|---|
| `gate.py` | daily | graduation gate: n≥30 ∧ CI>0 ∧ **beats control** ∧ DSR>0.95; verdicts ACCUMULATING/NULL/PROMISING/GRADUATE/NULL(≤control) |
| `control_arms.py` | 5 min | random-entry **control twins** (funding/pairs/vol) — controls must lose for an edge to be real |
| `edge_watchdog.py` | 20 min | reliability: heals a dead/stale job (heal-not-kill, single-label kickstart) |
| `edge_analyst.py` | daily | free-LLM honest brief (facts deterministic, LLM only narrates) |
| `discover.py` | 2 h | hunts new mispricings (triangular / x-venue funding / depeg), persistence-gated, free-LLM judged |
| `edge_tick_guard.py` | 30 min | data-integrity: flags impossible-pnl / garbage-tick / nan-price (the repair-artifact class) |
| `edge_capacity_auditor.py` | 2 h | realism: grades carries by real depth — *paper funding ≠ real* on thin alts |
| `edge_spend_warden.py` | 1 h | free-chain health + fallback-drift for the LLM helpers |
| `profit_monitor.py` | 15 min | **multi-channel precision profit monitor** (below) |

## The profit monitor — multi-channel in, precise out
Watches 6 channels and stays SILENT unless a genuinely **executable, depth-backed,
persistent** profit appears (no null spam, real math — not a reflexive "noise" call):
**funding-arb** (cross-venue perp funding differential) · **triangular** (within-venue
3-leg, atomic) · **stable-depeg** · **xspot** (cross-venue spot) · **dated-basis**
(cash & carry, definite expiry) · **graduated** (a bot beating control + gate).

Gates (all required): net ≥10bp (or ≤3-day breakeven / ≥5%/yr for carries) · depth ≥$5k
on every leg · persists ≥3 scans. Tracks per-channel base-rates (`--stats`), logs
confirmed signals to `profit_history.jsonl`, and records the closest **near-miss** so
"silent" is informative. Alerts multi-channel (iMessage + WhatsApp).

```bash
python3 status.py                 # one-command honest readout of the whole fleet
python3 profit_monitor.py -v      # show the real per-candidate math
python3 profit_monitor.py --stats # per-channel base-rates over all runs
python3 <bot>.py --report         # one bot's paper P&L
```

## Research harnesses (one-shot, not scheduled)
- `strategy_zoo.py` — 120 OSS TA strategies, in-sample→OOS→DSR + walk-forward → **null**.
- `structural_backtest.py` — pairs / cross-sectional reversal, honest → null.
- `xs_reversal_rigor.py` — the one survivor stress-tested (24 assets, grid, cost, WF, DSR) → null.

## Honest priors
These are **paper hypotheses, not verdicts**. A positive number means the premium showed
up in-sample, nothing more. Channels going silent / bots sitting flat are the *correct*
calibrated-market outputs — a structural bot that constantly fires is marking to mid.
Two channels (options put-call parity, DEX-vs-CEX) were ground-truthed and **rejected**
for real reasons (dirty units; gas/MEV-eaten). Rejection is a result, not a failure.
