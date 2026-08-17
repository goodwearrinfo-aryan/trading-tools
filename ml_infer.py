"""ML Inference Wrapper — loads model, returns entry probability."""

import pickle
import threading
import time
from pathlib import Path
from typing import Optional, Dict, Any

import numpy as np
import pandas as pd


class MLEntryFilter:
    """Inference wrapper for ML entry filter with background reloader."""
    
    def __init__(self, model_version: str = "latest", reload_interval: int = 5):
        self.model_version = model_version
        self.reload_interval = reload_interval
        self._model_artifacts = None
        self._feature_cols = []
        self._version = "unknown"
        self._lock = threading.RLock()
        self._reload_thread = None
        self._stop_reload = threading.Event()
        self._load_model(model_version)
        self._start_reloader()
    
    def _load_model(self, version: str):
        out_dir = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
        if version == "latest":
            models = list(out_dir.glob("entry_filter_v*.pkl"))
            if not models:
                return
            model_path = max(models, key=lambda p: p.stat().st_mtime)
        else:
            model_path = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models") / f"entry_filter_v{version}.pkl"
        
        try:
            with open(model_path, "rb") as f:
                artifacts = pickle.load(f)
            with self._lock:
                self._model_artifacts = artifacts
                self._feature_cols = artifacts.get("feature_cols", [])
                self._version = artifacts.get("version", "unknown")
            print(f"Loaded ML model v{self._version} with {len(self._feature_cols)} features")
        except Exception as e:
            print(f"Failed to load model: {e}")
    
    def _start_reloader(self):
        def reload_loop():
            last_mtime = 0
            out_dir = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
            while not self._stop_reload.is_set():
                try:
                    if self.model_version == "latest":
                        models = list(Path("/Users/aryanagarwal/Documents/edge-bots/ml_models").glob("entry_filter_v*.pkl"))
                        if models:
                            model_path = max(models, key=lambda p: p.stat().st_mtime)
                            mtime = model_path.stat().st_mtime
                            if mtime > last_mtime:
                                last_mtime = mtime
                                self._load_model("latest")
                                print(f"Model reloaded: v{self._version}")
                except Exception as e:
                    print(f"Reload check failed: {e}")
                time.sleep(self.reload_interval)
        
        self._reload_thread = threading.Thread(target=reload_loop, daemon=True)
        self._reload_thread.start()
    
    def stop(self):
        self._stop_reload.set()
        if self._reload_thread:
            self._reload_thread.join(timeout=2)
    
    def is_ready(self) -> bool:
        with self._lock:
            return self._model_artifacts is not None
    
    def predict(self, features_df: pd.DataFrame) -> np.ndarray:
        """Return probability of profitable entry for each row."""
        with self._lock:
            if not self.is_ready():
                return np.full(len(features_df), 0.5)  # neutral
            
            X = features_df[self._feature_cols].fillna(0).values
            X_s = self._model_artifacts["scaler"].transform(X)
            return self._model_artifacts["model"].predict_proba(X_s)[:, 1]
    
    def should_enter(self, features_df: pd.DataFrame, threshold: float = 0.6) -> np.ndarray:
        """Binary decision: enter if probability > threshold."""
        probs = self.predict(features_df)
        return probs > threshold
    
    def get_version(self) -> str:
        with self._lock:
            return self._version


# Global instance (lazy loaded)
_filter_instance = None


def get_filter(model_version: str = "latest") -> MLEntryFilter:
    """Get or create global filter instance."""
    global _filter_instance
    with _filter_instance.__class__.__new__(_filter_instance.__class__):
        pass  # placeholder for thread safety
    
    if _filter_instance is None or _filter_instance.model_version != model_version:
        _filter_instance = MLEntryFilter(model_version)
    return _filter_instance


def ml_entry_signal(
    symbol: str,
    timeframe: str,
    net_apy: float,
    funding_rate: float,
    basis: float,
    days_to_expiry: float,
    threshold: float = 0.6,
    model_version: str = "latest",
) -> Dict[str, Any]:
    """
    Convenience function for bot integration.
    Builds single-row features, returns {prob, should_enter, version}.
    """
    filter = get_filter(model_version)
    
    # Build minimal feature row (in production, use full build_features with history)
    ts = pd.Timestamp.now(tz="UTC")
    row = pd.DataFrame([{
        "symbol": symbol,
        "timestamp": ts,
        # Core signals
        f"funding_{symbol}_mean_12": funding_rate,
        f"funding_{symbol}_z_12": 0.0,
        f"basis_{symbol}_mean_12": basis,
        f"basis_{symbol}_z_12": 0.0,
        "days_to_expiry": days_to_expiry,
        "days_to_expiry_norm": min(days_to_expiry, 180) / 180,
        "is_roll_period": 1 if days_to_expiry <= 14 else 0,
        # Time features
        "sin_hour": np.sin(2 * np.pi * ts.hour / 24),
        "cos_hour": np.cos(2 * np.pi * ts.hour / 24),
        "asia_session": 1 if 0 <= ts.hour < 8 else 0,
        "london_session": 1 if 8 <= ts.hour < 16 else 0,
        "ny_session": 1 if 13 <= ts.hour < 21 else 0,
    }])
    
    # Ensure all feature cols present
    for col in filter._feature_cols:
        if col not in row.columns:
            row[col] = 0.0
    
    prob = filter.predict(row)[0]
    enter = prob > threshold
    
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "ml_prob": float(prob),
        "should_enter": bool(enter),
        "threshold": threshold,
        "model_version": filter.get_version(),
        "timestamp": ts.isoformat(),
    }


if __name__ == "__main__":
    # Test
    f = get_filter()
    print(f"ML Filter ready: {f.is_ready()}")
    print(f"Version: {f.version}")
    print(f"Features: {len(f._feature_cols)}")
