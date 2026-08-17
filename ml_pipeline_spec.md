# ML Pipeline Specification for Edge-Bots

## Objective
Replace heuristic `should_enter_from_signals()` with learned entry filter that predicts trade profitability per symbol/timeframe.

## Data Sources (Available Now)
| Source | Fields | Frequency | History |
|--------|--------|-----------|---------|
| `funding_rates` | ann_rate, venue, timestamp | 5-min | 30d via signal bus |
| `basis` | gross_basis, ann_basis, days_to_expiry | 5-min | 30d via signal bus |
| `ohlcv` | open, high, low, close, volume | 1h/4h/12h | ccxt (unlimited) |
| `spreads` | ann_spread, venues | 5-min | 30d via signal bus |
| `hedge_signals` | type, symbol, weight, reason | event | 30d via signal bus |
| `positions` | entry_net_apy, pnl, hold_time, exit_reason | event | bot state files |

## Target Definition
**Primary**: Binary classification — will this entry be profitable (PnL > 0 after fees)?
- Label: `1` if closed trade PnL > 0, `0` otherwise
- Alternative: Regression on net PnL (continuous)

**Horizon**: Next trade closure (variable hold: hours to weeks)

## Feature Engineering (v1)

### Per-Symbol Features (Rolling Windows)
| Window | Features |
|--------|----------|
| 1h (12 bars) | funding_rate: mean, std, z-score, skew |
| 4h (48 bars) | basis: mean, std, z-score, trend (slope) |
| 24h (24 bars @ 1h) | OI change, volume profile, spread percentiles |
| 168h (1w) | regime: funding>0 ratio, basis>0 ratio, vol regime |

### Structural Features
- `days_to_expiry` (normalized: 0-1)
- `time_of_day` (sin/cos encoding for session effects)
- `day_of_week` (one-hot)
- `is_quarter_end` (roll period flag)
- `current_position_count` (portfolio heat)

### Cross-Asset Features
- BTC basis correlation with ETH basis
- Funding rate spread (BTC - ETH)
- Global basis percentile (across all symbols)

### Lag Features (Leakage-Safe)
- All rolling stats use `shift(1)` — only data available *before* entry time
- No forward-looking windows

## Validation Scheme
**Walk-Forward with Purging**:
```
Train: 90 days → Purge: 7 days (embargo) → Test: 30 days → Roll 30 days
```
- Prevents leakage from overlapping trades
- Embargo gap = max hold time (14 days for roll buffer)

**Metrics**:
- Precision@K (top 20% signals)
- ROC-AUC
- Profit factor of ML-filtered vs unfiltered
- Calibration curve (predicted prob vs actual win rate)

## Model v1 (Baseline)
- **Algorithm**: Logistic Regression (L2) / Ridge Classifier
- **Why**: Interpretable, fast, low overfit risk with limited labels
- **Features**: ~50 engineered features
- **Regularization**: CV on train fold (TimeSeriesSplit n_splits=5)

## Model v2 (If v1 Works)
- **Algorithm**: LightGBM (objective=binary, metric=auc)
- **Early stopping**: 50 rounds on validation
- **Feature importance**: SHAP for interpretability

## Integration with Bots
```
Bot scan loop:
  1. Compute candidate net_apy, depth, volume
  2. Build feature vector at scan timestamp
  3. Call ml_score(symbol, timeframe, features) → probability
  4. Enter if prob > threshold AND heuristic filters pass
  5. Log (features, prob, actual_outcome) for retraining
```

**Threshold Tuning**: Grid search over probability threshold (0.5-0.9) optimizing profit factor.

## Retraining Schedule
- **Daily**: Incremental fit (if using SGDClassifier) or full retrain
- **Weekly**: Full walk-forward revalidation
- **Monthly**: Feature review, add/remove based on importance

## Data Storage
- **Features + Labels**: Parquet partitioned by date (`ml_data/date=YYYY-MM-DD/`)
- **Model Artifacts**: `ml_models/{model_name}_v{version}.pkl`
- **Predictions Log**: `ml_predictions_{timeframe}.jsonl` (for audit)

## First Deliverables
1. `ml_features.py` — feature builder (pure functions, testable)
2. `ml_train.py` — walk-forward training script
3. `ml_infer.py` — inference wrapper (loads model, returns prob)
4. `ml_pipeline.py` — orchestrator (retrain + predict loop)
5. Unit tests for feature builder (deterministic)

## Risks & Mitigations
| Risk | Mitigation |
|------|------------|
| Few labels (n<100) | Start with heuristic labels + transfer learning; use class_weight |
| Regime change | Rolling validation detects decay; auto-retrain trigger |
| Leakage | Strict purge/embargo; feature audit script |
| Overfit to BTC | Group K-fold by symbol; require ETH performance too |
