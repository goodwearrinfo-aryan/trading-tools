#!/usr/bin/env python3
"""
ml_regime.py — Phase A3: ML & Regime Enhancement

1. Regime Detection — HMM/volatility classifier for market regime
2. Feature Expansion — funding z-scores, cross-venue correlation, order-flow features
3. Walk-Forward Retrain — Automated weekly retrain with model versioning
4. Model Monitoring — Prediction drift, feature importance decay, PSR tracking
"""

import json
import pickle
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, asdict
from collections import defaultdict
import logging

# Try to import hmmlearn for HMM regime detection
try:
    from hmmlearn import hmm
    HMM_AVAILABLE = True
except ImportError:
    HMM_AVAILABLE = False

from sklearn.preprocessing import StandardScaler
from sklearn.preprocessing import StandardScaler
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest
from scipy import stats
from scipy.stats import norm
import time

from config import BASE_SLIPPAGE_BPS, CHANNEL_SLIPPAGE_MULT, VENUE_PRIORITY

logger = logging.getLogger(__name__)

# ============================================================================
# 1. REGIME DETECTION
# ============================================================================

class RegimeDetector:
    """
    Market regime detection using HMM and volatility clustering.
    
    Regimes:
    - 0: Low volatility / trending (bull)
    - 1: High volatility / mean-reverting (bear/crisis)
    - 2: Transition / uncertain
    """
    
    def __init__(self, n_regimes: int = 3, lookback_window: int = 100):
        self.n_regimes = n_regimes
        self.lookback_window = lookback_window
        self.hmm_model = None
        self.scaler = StandardScaler()
        self.regime_history: List[Dict] = []
        self.fitted = False
        
    def prepare_features(self, returns: pd.Series, volume: pd.Series = None) -> np.ndarray:
        """Prepare features for HMM from returns and volume."""
        features = []
        
        # Return features
        features.append(returns.values)
        features.append(returns.rolling(5).std().values)  # 5-period volatility
        features.append(returns.rolling(20).std().values)  # 20-period volatility
        
        # Rolling skew/kurtosis
        features.append(returns.rolling(20).skew().values)
        features.append(returns.rolling(20).kurt().values)
        
        # Volume features (if available)
        if volume is not None:
            features.append(volume.values)
            features.append(volume.rolling(5).mean().values)
            features.append(volume.rolling(20).mean().values)
        
        # Stack and handle NaN
        X = np.column_stack(features)
        X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)
        return X
    
    def fit(self, returns: pd.Series, volume: pd.Series = None):
        """Fit HMM on historical data."""
        X = self.prepare_features(returns, volume)
        X_scaled = self.scaler.fit_transform(X)
        
        # Fit HMM
        self.hmm_model = hmm.GaussianHMM(
            n_components=3,
            covariance_type="full",
            n_iter=100,
            random_state=42
        )
        self.hmm_model.fit(X_scaled)
        self.fitted = True
        
        # Get regime sequence
        regimes = self.hmm_model.predict(X_scaled)
        
        # Map regimes to meaningful labels based on volatility
        regime_vol = {}
        for r in range(3):
            mask = regimes == r
            if mask.any():
                regime_vol[r] = np.std(returns[mask])
        
        # Sort regimes by volatility: 0=low, 1=high, 2=medium
        sorted_regimes = sorted(regime_vol.items(), key=lambda x: x[1])
        regime_map = {old: new for new, (old, _) in enumerate(sorted_regimes)}
        
        self.regime_map = regime_map
        return regime_map
    
    def predict_regime(self, returns: pd.Series, volume: pd.Series = None) -> Tuple[int, np.ndarray]:
        """Predict current regime and probabilities."""
        if not self.fitted or self.hmm_model is None:
            return 2, np.array([0.33, 0.34, 0.33])  # uncertain
        
        X = self.prepare_features(returns.iloc[-self.lookback_window:], 
                                  volume.iloc[-self.lookback_window:] if volume is not None else None)
        X_scaled = self.scaler.transform(X)
        
        # Get regime probabilities
        log_probs = self.hmm_model.predict_proba(X_scaled[-1:])
        probs = np.exp(log_probs[0])
        
        # Predict regime
        raw_regime = np.argmax(probs)
        mapped_regime = self.regime_map.get(raw_regime, 2)
        
        return mapped_regime, probs
    
    def get_regime_name(self, regime: int) -> str:
        names = {0: "low_vol_trending", 1: "high_vol_mean_reverting", 2: "transition"}
        return names.get(regime, "unknown")


class VolatilityRegimeDetector:
    """
    Simpler volatility-based regime detector using rolling statistics.
    Faster and more interpretable than HMM.
    """
    
    def __init__(self, window: int = 20, vol_threshold_low: float = 0.01, vol_threshold_high: float = 0.03):
        self.window = window
        self.vol_threshold_low = vol_threshold_low
        self.vol_threshold_high = vol_threshold_high
        
    def detect_regime(self, returns: pd.Series) -> Tuple[int, Dict]:
        """
        Detect regime based on rolling volatility.
        
        Returns: (regime, info_dict)
        Regimes: 0=low_vol, 1=high_vol, 2=medium
        """
        if len(returns) < self.window * 2:
            return 2, {"regime": "insufficient_data"}
        
        vol = returns.rolling(self.window).std().iloc[-1]
        mean_vol = returns.rolling(self.window * 5).std().iloc[-1]
        
        info = {
            "current_vol": float(vol),
            "mean_vol": float(mean_vol),
            "vol_ratio": float(vol / mean_vol) if mean_vol > 0 else 1.0
        }
        
        if vol < self.vol_threshold_low:
            regime = 0  # low_vol_trending
            regime_name = "low_vol_trending"
        elif vol > self.vol_threshold_high:
            regime = 1  # high_vol_mean_reverting
            regime_name = "high_vol_mean_reverting"
        else:
            regime = 2  # transition
            regime_name = "transition"
            
        info["regime"] = regime_name
        info["regime_id"] = regime
        
        return regime, info
    
    def get_regime_name(self, regime: int) -> str:
        names = {0: "low_vol_trending", 1: "high_vol_mean_reverting", 2: "transition"}
        return names.get(regime, "unknown")


# ============================================================================
# 2. FEATURE EXPANSION
# ============================================================================

class FeatureExpander:
    """
    Expanded feature engineering for ML signals.
    
    Categories:
    - Funding z-scores (12, 48, 288 periods)
    - Basis z-scores and term structure
    - Cross-venue correlation
    - Order-flow features (proxy from price action)
    - Cross-asset features (BTC correlation, ETH correlation)
    - Time features (cyclical encodings)
    - Regime features
    """
    
    def __init__(self, regime_detector: VolatilityRegimeDetector = None):
        self.regime_detector = regime_detector or VolatilityRegimeDetector()
        
    def expand_features(self, 
                       funding_df: pd.DataFrame,
                       basis_df: pd.DataFrame,
                       spreads_df: pd.DataFrame,
                       hedges_df: pd.DataFrame,
                       regime: int = 2) -> pd.DataFrame:
        """
        Expand features with regime-aware features.
        """
        # Start with base features (would call ml_features.build_features in real impl)
        # For now, return empty DataFrame with expected structure
        expanded = pd.DataFrame()
        
        # Funding z-scores
        for sym in ["BTC", "ETH", "SOL"]:
            for window in [12, 48, 288]:
                col = f"funding_{sym}_z_{window}"
                if col in funding_df.columns:
                    pass  # already in base features
        
        # Regime features (one-hot)
        expanded["regime_low_vol"] = 1 if regime == 0 else 0
        expanded["regime_high_vol"] = 1 if regime == 1 else 0
        expanded["regime_transition"] = 1 if regime == 2 else 0
        
        # Regime interaction features
        # e.g., funding * regime
        
        return expanded
    
    def add_cross_venue_features(self, spreads_df: pd.DataFrame) -> pd.DataFrame:
        """Add cross-venue correlation features."""
        # Correlation between venues for same symbol
        # BTC funding correlation: binance vs bybit vs okx
        pass
    
    def add_order_flow_features(self, spreads_df: pd.DataFrame) -> pd.DataFrame:
        """Add order-flow proxy features from price action."""
        # Kyle's lambda, VPIN proxy, trade intensity
        pass


# ============================================================================
# 3. WALK-FORWARD RETRAIN ORCHESTRATOR
# ============================================================================

class RetrainOrchestrator:
    """
    Automated walk-forward retraining with model versioning.
    
    Features:
    - Weekly retrain schedule
    - Model versioning with MLflow-style tracking
    - Automatic model promotion based on gates
    - Rollback capability
    """
    
    def __init__(self, model_dir: Path = None, config: Dict = None):
        self.model_dir = model_dir or Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
        self.model_dir.mkdir(parents=True, exist_ok=True)
        
        self.config = {
            "retrain_interval_hours": 168,  # weekly
            "min_samples_for_retrain": 100,
            "gates": {
                "auc_min": 0.55,
                "precision_at_20_min": 0.55,
                "brier_max": 0.25,
                "profit_factor_min": 1.2,
            },
            "model_progression": [
                {"name": "v1_logistic", "model": "LogisticRegression", "params": {"C": 1.0, "class_weight": "balanced", "max_iter": 1000}},
                {"name": "v2_ridge", "model": "RidgeClassifier", "params": {"alpha": 1.0}},
                {"name": "v3_lgbm", "model": "LGBMClassifier", "params": {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 5}, "min_labels": 500},
            ],
            "n_splits": 5,
            "train_window_days": 90,
            "purge_days": 7,
            "test_window_days": 30,
            "step_days": 30,
        }
        self.config.update(config or {})
        
        self.retrain_history: List[Dict] = []
        self.current_model = None
        self.current_version = None
        
    def should_retrain(self, last_retrain: datetime = None) -> bool:
        """Check if retraining is needed."""
        if last_retrain is None:
            return True
        hours_since = (datetime.now(timezone.utc) - last_retrain).total_seconds() / 3600
        return hours_since >= self.config["retrain_interval_hours"]
    
    def run_retrain_cycle(self, 
                          labeled_df: pd.DataFrame,
                          version: str = None) -> Dict:
        """
        Execute one retraining cycle with walk-forward validation.
        """
        from ml_train import walk_forward_train, save_model, check_gates
        
        version = version or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        logger.info(f"Starting retrain cycle {version}")
        
        start_time = time.time()
        
        try:
            # Run walk-forward training
            artifacts = walk_forward_train(labeled_df, self.config)
            
            if "error" in artifacts:
                return {"error": artifacts["error"], "version": version}
            
            # Check gates
            gates = check_gates(artifacts)
            
            # Save model
            version = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            model_path = save_model(artifacts, version)
            
            # Record history
            record = {
                "version": version,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "duration_seconds": time.time() - start_time,
                "gates": gates,
                "model_path": str(model_path),
                "n_samples": len(labeled_df) if hasattr(labeled_df, '__len__') else 0,
            }
            self.retrain_history.append(record)
            
            # Update current model
            self.current_model = artifacts.get("model")
            self.current_version = version
            
            return {
                "version": version,
                "gates": gates,
                "model_path": str(model_path),
                "duration": time.time() - start_time,
                "passed_gates": gates.get("all_passed", False)
            }
            
        except Exception as e:
            logger.error(f"Retrain cycle failed: {e}")
            return {"error": str(e), "version": version}
    
    def get_model_versions(self) -> List[Dict]:
        """List all saved model versions."""
        models = []
        for p in sorted(self.model_dir.glob("entry_filter_v*.pkl"), 
                       key=lambda p: p.stat().st_mtime, reverse=True):
            models.append({
                "version": p.stem.replace("entry_filter_v", ""),
                "path": str(p),
                "size_mb": p.stat().st_size / 1024 / 1024,
                "created": datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat()
            })
        return models
    
    def rollback_to_version(self, version: str) -> bool:
        """Rollback to a previous model version."""
        model_path = self.model_dir / f"entry_filter_v{version}.pkl"
        if not model_path.exists():
            return False
        
        # Load and set as current
        try:
            with open(model_path, "rb") as f:
                self.current_model = pickle.load(f)
            self.current_version = version
            logger.info(f"Rolled back to version {version}")
            return True
        except Exception as e:
            logger.error(f"Rollback failed: {e}")
            return False


# ============================================================================
# 4. MODEL MONITORING
# ============================================================================

class ModelMonitor:
    """
    Real-time model monitoring for drift detection and performance tracking.
    
    Tracks:
    - Prediction drift (distribution shift)
    - Feature importance decay
    - PSR over time
    - Calibration drift
    - Prediction latency
    """
    
    def __init__(self, window_size: int = 1000, drift_threshold: float = 0.1):
        self.window_size = window_size
        self.drift_threshold = drift_threshold
        
        self.predictions: List[Dict] = []
        self.performance_history: List[Dict] = []
        self.feature_importance_history: List[Dict] = []
        self.drift_alerts: List[Dict] = []
        
    def log_prediction(self, 
                      features: Dict[str, float],
                      prediction: float,
                      true_label: Optional[float] = None,
                      regime: int = 2,
                      latency_ms: float = 0):
        """Log a prediction for monitoring."""
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "features": features,
            "prediction": prediction,
            "true_label": true_label,
            "regime": regime,
            "latency_ms": latency_ms
        }
        self.predictions.append(record)
        
        # Maintain window
        if len(self.predictions) > self.window_size:
            self.predictions = self.predictions[-self.window_size:]
    
    def log_performance(self, metrics: Dict[str, float]):
        """Log performance metrics at regular intervals."""
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **metrics
        }
        self.performance_history.append(record)
        
        if len(self.performance_history) > 100:
            self.performance_history = self.performance_history[-100:]
    
    def log_feature_importance(self, importance: Dict[str, float]):
        """Log feature importance from model."""
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "importance": importance
        }
        self.feature_importance_history.append(record)
        
        if len(self.feature_importance_history) > 50:
            self.feature_importance_history = self.feature_importance_history[-50:]
    
    def check_prediction_drift(self) -> Dict[str, Any]:
        """Check for prediction distribution drift."""
        if len(self.predictions) < 100:
            return {"drift_detected": False, "reason": "insufficient_data"}
        
        recent = self.predictions[-100:]
        older = self.predictions[-200:-100] if len(self.predictions) >= 200 else []
        
        if not older:
            return {"drift_detected": False, "reason": "insufficient_history"}
        
        recent_preds = [p["prediction"] for p in recent]
        older_preds = [p["prediction"] for p in older]
        
        # KS test for distribution shift
        ks_stat, p_value = stats.ks_2samp(recent_preds, older_preds)
        
        drift_detected = p_value < 0.05 and ks_stat > self.drift_threshold
        
        result = {
            "drift_detected": drift_detected,
            "ks_statistic": float(ks_stat),
            "p_value": float(p_value),
            "recent_mean": float(np.mean(recent_preds)),
            "older_mean": float(np.mean(older_preds)),
            "threshold": self.drift_threshold
        }
        
        if drift_detected:
            alert = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": "prediction_drift",
                **result
            }
            self.drift_alerts.append(alert)
            logger.warning(f"Prediction drift detected: KS={ks_stat:.3f}, p={p_value:.3f}")
            
        return result
    
    def check_feature_importance_decay(self) -> Dict[str, Any]:
        """Check if feature importance has decayed significantly."""
        if len(self.feature_importance_history) < 2:
            return {"decay_detected": False, "reason": "insufficient_history"}
        
        current = self.feature_importance_history[-1]["importance"]
        previous = self.feature_importance_history[-2]["importance"]
        
        # Compare top features
        all_features = set(current.keys()) | set(previous.keys())
        decay_results = {}
        
        for feat in all_features:
            curr = current.get(feat, 0)
            prev = previous.get(feat, 0)
            if prev > 0:
                change = (curr - prev) / prev
                decay_results[feat] = change
        
        # Check if top features decayed significantly
        top_features = sorted(current.items(), key=lambda x: x[1], reverse=True)[:10]
        significant_decay = any(
            decay_results.get(feat, 0) < -0.3 for feat, _ in top_features
        )
        
        return {
            "decay_detected": significant_decay,
            "feature_changes": decay_results,
            "top_features": [f for f, _ in top_features]
        }
    
    def get_psr_over_time(self, returns: pd.Series) -> float:
        """Compute PSR over time for monitoring."""
        if len(returns) < 10:
            return 0.0
        
        r = returns.dropna()
        sr = r.mean() / r.std() if r.std() > 0 else 0
        n = len(r)
        z = (r - r.mean()) / r.std()
        sk = (z ** 3).mean()
        ku = (z ** 4).mean()
        denom = np.sqrt(max(1e-9, 1 - sk * sr + ((ku - 1) / 4) * sr * sr))
        if denom == 0:
            return 0.0
        return norm.cdf(sr * np.sqrt(n - 1) / denom)
    
    def get_monitoring_report(self) -> Dict[str, Any]:
        """Get comprehensive monitoring report."""
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "n_predictions": len(self.predictions),
            "n_performance_records": len(self.performance_history),
            "recent_drift_check": self.check_prediction_drift() if len(self.predictions) >= 100 else None,
            "feature_importance_decay": self.check_feature_importance_decay() if len(self.feature_importance_history) >= 2 else None,
            "recent_alerts": self.drift_alerts[-5:],
            "prediction_stats": {
                "mean": float(np.mean([p["prediction"] for p in self.predictions[-100:]])) if self.predictions else 0,
                "std": float(np.std([p["prediction"] for p in self.predictions[-100:]])) if self.predictions else 0,
                "regime_distribution": self._get_regime_distribution()
            }
        }
    
    def _get_regime_distribution(self) -> Dict[int, int]:
        if not self.predictions:
            return {}
        regimes = [p.get("regime", 2) for p in self.predictions[-100:]]
        from collections import Counter
        return dict(Counter(regimes))


# ============================================================================
# INTEGRATION: ML ENHANCER FOR EXECUTION ENGINE
# ============================================================================

class MLEnhancer:
    """
    Integrate Phase A3 ML enhancements into ExecutionEngine.
    """
    
    def __init__(self, execution_engine):
        self.engine = execution_engine
        self.regime_detector = VolatilityRegimeDetector()
        self.feature_expander = FeatureExpander(self.regime_detector)
        self.retrain_orchestrator = RetrainOrchestrator()
        self.monitor = ModelMonitor()
        self.current_regime = 2
        
    def init_ml_enhancements(self, 
                            enable_regime: bool = True,
                            enable_feature_expansion: bool = True,
                            enable_auto_retrain: bool = True,
                            enable_monitoring: bool = True):
        """Initialize Phase A3 ML enhancements."""
        self.ml_config = {
            "enable_regime": enable_regime,
            "enable_feature_expansion": enable_feature_expansion,
            "enable_auto_retrain": enable_auto_retrain,
            "enable_monitoring": enable_monitoring
        }
        print(f"[ml] Phase A3 enhancements initialized: {self.ml_config}")
        
    def get_current_regime(self, returns: pd.Series = None) -> int:
        """Get current market regime."""
        if not self.ml_config["enable_regime"]:
            return 2  # transition
            
        if returns is not None:
            regime, info = self.regime_detector.detect_regime(returns)
            self.current_regime = regime
            return regime
        return self.current_regime
    
    def get_regime_info(self) -> Dict:
        return {
            "current_regime": self.current_regime,
            "regime_name": self.regime_detector.get_regime_name(self.current_regime),
            "enabled": self.ml_config["enable_regime"]
        }
    
    def expand_signal_features(self, signal: str, base_features: Dict) -> Dict:
        """Expand signal features with regime and cross-venue features."""
        if not self.ml_config["enable_feature_expansion"]:
            return base_features
            
        expanded = base_features.copy()
        expanded["regime"] = self.current_regime
        expanded["regime_low_vol"] = 1 if self.current_regime == 0 else 0
        expanded["regime_high_vol"] = 1 if self.current_regime == 1 else 0
        expanded["regime_transition"] = 1 if self.current_regime == 2 else 0
        
        # Add regime interaction features
        for key, val in base_features.items():
            if isinstance(val, (int, float)) and "funding" in key.lower():
                expanded[f"{key}_x_regime_low"] = val * (1 if self.current_regime == 0 else 0)
                expanded[f"{key}_x_regime_high"] = val * (1 if self.current_regime == 1 else 0)
                
        return expanded
    
    def check_model_health(self) -> Dict:
        """Check model health and drift."""
        if not self.ml_config["enable_monitoring"]:
            return {"enabled": False}
        return self.monitor.get_monitoring_report()
    
    def log_prediction(self, signal: str, prediction: float, true_label: float = None, 
                      features: Dict = None, latency_ms: float = 0):
        """Log prediction for monitoring."""
        if not self.ml_config["enable_monitoring"]:
            return
            
        returns = None  # would need price data
        regime = self.current_regime
        
        self.monitor.log_prediction(
            features=features or {},
            prediction=prediction,
            true_label=true_label,
            regime=regime,
            latency_ms=0
        )
        
        # Check for drift periodically
        if len(self.monitor.predictions) % 100 == 0:
            drift = self.monitor.check_prediction_drift()
            if drift.get("drift_detected"):
                self.engine.record_venue_failure("ml_model", Exception(f"Drift detected: {drift}"))
    
    def trigger_retrain(self, labeled_df: pd.DataFrame = None) -> Dict:
        """Manually trigger retraining."""
        if not self.ml_config["enable_auto_retrain"]:
            return {"enabled": False}
            
        if labeled_df is None:
            # Would load from data pipeline
            return {"error": "No labeled data provided"}
            
        return self.retrain_orchestrator.run_retrain_cycle(labeled_df)
    
    def get_ml_status(self) -> Dict:
        """Get comprehensive ML status."""
        return {
            "regime": self.get_regime_info(),
            "model_version": self.retrain_orchestrator.current_version,
            "model_history": self.retrain_orchestrator.get_model_versions()[:5],
            "monitoring": self.monitor.get_monitoring_report() if self.ml_config["enable_monitoring"] else None,
            "retrain_history": self.retrain_orchestrator.retrain_history[-5:],
            "config": self.ml_config
        }


# Quick test
if __name__ == "__main__":
    # Test regime detector
    np.random.seed(42)
    returns = pd.Series(np.random.normal(0, 0.02, 1000))
    
    detector = VolatilityRegimeDetector()
    regime, info = detector.detect_regime(returns)
    print(f"Regime: {regime} ({info})")
    
    # Test retrain orchestrator
    orch = RetrainOrchestrator()
    print(f"Model versions: {orch.get_model_versions()[:3]}")
    
    # Test monitor
    monitor = ModelMonitor()
    for i in range(150):
        monitor.log_prediction({}, np.random.random(), regime=0 if i < 75 else 1)
    drift = monitor.check_prediction_drift()
    print(f"Drift check: {drift}")
    
    print("Phase A3 components initialized successfully!")