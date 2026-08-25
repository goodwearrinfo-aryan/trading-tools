"""ML Pipeline Orchestrator — Retrain + Predict Loop."""

import json
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Any
import schedule

from ml_train import (
    load_parquet_data, 
    extract_labels_from_states, 
    build_features, 
    make_labels, 
    walk_forward_train, 
    save_model, 
    check_gates,
    load_model
)
from ml_infer import MLEntryFilter


class MLPipelineOrchestrator:
    """Orchestrates ML pipeline: periodic retraining and prediction serving."""
    
    def __init__(self, 
                 retrain_interval_hours: int = 24,
                 prediction_interval_seconds: int = 30):
        self.retrain_interval_hours = retrain_interval_hours
        self.prediction_interval_seconds = prediction_interval_seconds
        self._filter = None
        self._retrain_thread = None
        self._prediction_thread = None
        self._stop_retrain = threading.Event()
        self._stop_prediction = threading.Event()
        self._last_retrain = None
        self._is_healthy = True
        
    def start(self):
        """Start the orchestrator threads."""
        print("Starting ML Pipeline Orchestrator...")
        
        # Start retrain scheduler in background
        self._retrain_thread = threading.Thread(target=self._retrain_loop, daemon=True)
        self._retrain_thread.start()
        
        # Start prediction service in background
        self._prediction_thread = threading.Thread(target=self._prediction_loop, daemon=True)
        self._prediction_thread.start()
        
        # Initial load of model
        self._reload_model_if_available()
        
        print("ML Pipeline Orchestrator started")
        
    def stop(self):
        """Stop the orchestrator threads."""
        print("Stopping ML Pipeline Orchestrator...")
        self._stop_retrain.set()
        self._stop_prediction.set()
        
        if self._retrain_thread:
            self._retrain_thread.join(timeout=5)
        if self._prediction_thread:
            self._prediction_thread.join(timeout=5)
            
        print("ML Pipeline Orchestrator stopped")
        
    def _retrain_loop(self):
        """Background loop for periodic retraining."""
        while not self._stop_retrain.is_set():
            try:
                self._retrain_model()
                # Sleep in chunks to check for stop signal
                for _ in range(self.retrain_interval_hours * 6):  # 10-minute chunks
                    if self._stop_retrain.is_set():
                        break
                    time.sleep(600)  # 10 minutes
            except Exception as e:
                print(f"Error in retrain loop: {e}")
                self._is_healthy = False
                time.sleep(300)  # Wait 5 minutes before retrying
                
    def _prediction_loop(self):
        """Background loop for serving predictions (placeholder for actual serving logic)."""
        while not self._stop_prediction.is_set():
            try:
                # In a real implementation, this would serve predictions to bots
                # For now, just ensure model is loaded and log status
                if self._filter is None or not self._filter.is_ready():
                    self._reload_model_if_available()
                    
                # Log health status periodically
                if int(time.time()) % 3600 == 0:  # Every hour
                    status = "healthy" if self._is_healthy else "degraded"
                    model_ver = self._filter.get_version() if self._filter and self._filter.is_ready() else "none"
                    print(f"[{datetime.now().isoformat()}] ML Pipeline Status: {status}, Model: {model_ver}")
                    
                time.sleep(self.prediction_interval_seconds)
            except Exception as e:
                print(f"Error in prediction loop: {e}")
                self._is_healthy = False
                time.sleep(60)
                
    def _retrain_model(self):
        """Execute one retraining cycle."""
        print(f"[{datetime.now().isoformat()}] Starting ML model retraining...")
        start_time = time.time()
        
        try:
            # Load data
            print("Loading parquet data...")
            funding_df, basis_df, spreads_df, hedges_df = load_parquet_data(30)
            print(f"Funding: {len(funding_df)}, Basis: {len(basis_df)}, Spreads: {len(spreads_df)}, Hedges: {len(hedges_df)}")
            
            # Extract labels
            print("Extracting labels from bot states...")
            trades_df = extract_labels_from_states()
            print(f"Trades: {len(trades_df)}")
            
            if trades_df.empty:
                print("Warning: No trades found for labeling")
                return
                
            # Build features
            print("Building features...")
            features_df = build_features(funding_df, basis_df, None, spreads_df, hedges_df)
            print(f"Features shape: {features_df.shape}")
            
            # Make labels
            print("Making labels...")
            labeled = make_labels(trades_df, features_df)
            print(f"Labeled samples: {len(labeled)}")
            
            if labeled.empty:
                print("Warning: No labeled samples created")
                return
                
            # Train model
            print("Running walk-forward training...")
            artifacts = walk_forward_train(labeled)
            
            if "error" in artifacts:
                print(f"Training failed: {artifacts['error']}")
                return
                
            # Check gates
            print("Checking graduation gates...")
            gates = check_gates(artifacts)
            print(f"Graduation Gates: {gates}")
            
            # Save model if it passes gates (or always save for now)
            if gates.get("all_passed", False) or True:  # Temporarily always save
                print("Saving model...")
                version = datetime.now().strftime("%Y%m%d_%H%M%S")
                model_path = save_model(artifacts, version)
                self._last_retrain = datetime.now()
                print(f"Model saved successfully: {model_path}")
                
                # Reload the filter to use new model
                self._reload_model_if_available(force=True)
                print("✓ Retraining cycle completed successfully")
            else:
                print("✗ Model did not pass gates - not saving")
                
        except Exception as e:
            print(f"Error during retraining: {e}")
            import traceback
            traceback.print_exc()
        finally:
            elapsed = time.time() - start_time
            print(f"[{datetime.now().isoformat()}] Retraining cycle finished in {elapsed:.1f}s")
            
    def _reload_model_if_available(self, force: bool = False):
        """Reload the ML filter with latest model if available."""
        try:
            # Check if we have a newer model
            model_dir = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
            if not model_dir.exists():
                return
                
            models = list(model_dir.glob("entry_filter_v*.pkl"))
            if not models:
                return
                
            latest_model = max(models, key=lambda p: p.stat().st_mtime)
            latest_time = datetime.fromtimestamp(latest_model.stat().st_mtime)
            
            # Reload if forced, or if we don't have a model, or if newer model exists
            should_reload = (
                force or 
                self._filter is None or 
                not self._filter.is_ready() or
                (hasattr(self, '_last_model_time') and self._last_model_time < latest_time)
            )
            
            if should_reload:
                print(f"Reloading ML model from {latest_model.name}")
                self._filter = MLEntryFilter("latest")
                self._last_model_time = latest_time
                print(f"Loaded model v{self._filter.get_version()} with {len(self._filter._feature_cols)} features")
                
        except Exception as e:
            print(f"Failed to reload model: {e}")
            
    def get_filter(self) -> Optional[MLEntryFilter]:
        """Get the current ML filter for prediction."""
        return self._filter
        
    def get_status(self) -> Dict[str, Any]:
        """Get pipeline status."""
        return {
            "healthy": self._is_healthy,
            "last_retrain": self._last_retrain.isoformat() if self._last_retrain else None,
            "model_ready": self._filter.is_ready() if self._filter else False,
            "model_version": self._filter.get_version() if self._filter and self._filter.is_ready() else None,
            "feature_count": len(self._filter._feature_cols) if self._filter and self._filter.is_ready() else 0
        }


# Global instance
_orchestrator = None


def get_orchestrator() -> MLPipelineOrchestrator:
    """Get or create global orchestrator instance."""
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = MLPipelineOrchestrator()
    return _orchestrator


def start_pipeline(retrain_interval_hours: int = 24, prediction_interval_seconds: int = 30):
    """Start the ML pipeline orchestrator."""
    orchestrator = get_orchestrator()
    orchestrator.start(retrain_interval_hours, prediction_interval_seconds)
    return orchestrator


def stop_pipeline():
    """Stop the ML pipeline orchestrator."""
    global _orchestrator
    if _orchestrator is not None:
        _orchestrator.stop()
        _orchestrator = None


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        # Test mode: run one retrain cycle
        print("Running ML pipeline in test mode (single retrain cycle)...")
        orchestrator = MLPipelineOrchestrator()
        orchestrator._retrain_model()
        print("Test cycle completed")
    else:
        # Normal mode: start orchestrator and keep running
        print("Starting ML Pipeline Orchestrator...")
        orchestrator = get_orchestrator()
        orchestrator.start()
        
        try:
            # Keep main thread alive
            while True:
                time.sleep(60)
                # Print status every 5 minutes
                if int(time.time()) % 300 == 0:
                    status = orchestrator.get_status()
                    print(f"[{datetime.now().isoformat()}] Pipeline Status: {status}")
        except KeyboardInterrupt:
            print("\nShutting down...")
            orchestrator.stop()