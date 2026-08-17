"""ML Walk-Forward Training Script — Production Ready."""

import json
import pickle
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime, timedelta
from sklearn.linear_model import LogisticRegression, RidgeClassifier
from sklearn.dummy import DummyClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import roc_auc_score, precision_recall_fscore_support, brier_score_loss
from sklearn.preprocessing import StandardScaler

from ml_features import load_parquet_data, extract_labels_from_states, load_signal_panel, build_features, make_labels


CONFIG = {
    "train_window_days": 90,
    "purge_days": 7,
    "test_window_days": 30,
    "step_days": 30,
    "n_splits": 5,
    "min_trades_per_fold": 30,
    "min_ic_threshold": 0.02,
    "auc_gate": 0.55,
    "prec_at_20_gate": 0.55,
    "brier_gate": 0.25,
    "calibration_gate": 0.1,
    "profit_factor_gate": 1.2,
}

MODEL_PROGRESSION = [
    {"name": "v1_logistic", "model": "LogisticRegression", "params": {"C": 1.0, "class_weight": "balanced", "max_iter": 1000}},
    {"name": "v2_ridge", "model": "RidgeClassifier", "params": {"alpha": 1.0}},
    {"name": "v3_lgbm", "model": "LGBMClassifier", "params": {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 5}, "min_labels": 500},
]


def walk_forward_train(
    labeled_df: pd.DataFrame,
    config: dict = None,
) -> dict:
    """
    Walk-forward training with purging.
    Returns: dict with model, scaler, metrics per fold, feature_importance
    """
    if labeled_df.empty:
        return {"error": "No labeled data"}
    
    config = config or CONFIG
    
    # Sort by timestamp
    labeled_df = labeled_df.sort_index()
    
    # Prepare X, y
    feature_cols = [c for c in labeled_df.columns if c not in ["label", "target_pnl", "symbol", "pnl", "net_apy", "timeframe", "bot", "timestamp"]]
    X = labeled_df[feature_cols].fillna(0).values
    y = labeled_df["label"].values
    
    # TimeSeriesSplit with purge
    # 5-min bars: 288 per day
    tscv = TimeSeriesSplit(
        n_splits=config["n_splits"], 
        test_size=config["test_window_days"] * 288, 
        gap=config["purge_days"] * 288
    )
    
    fold_metrics = []
    models = []
    
    for fold, (train_idx, test_idx) in enumerate(tscv.split(X)):
        X_train, X_test = X[train_idx], X[test_idx]
        y_train, y_test = y[train_idx], y[test_idx]
        
        if len(np.unique(y_train)) < 2:
            print(f"Fold {fold}: Skipping - only one class in training")
            continue
        
        # Scale
        scaler = StandardScaler()
        X_train_s = scaler.fit_transform(X_train)
        X_test_s = scaler.transform(X_test)
        
        # Try models in progression
        best_model = None
        best_auc = 0
        
        for model_config in MODEL_PROGRESSION:
            if model_config.get("min_labels", 0) > len(y_train):
                continue
            
            if model_config["model"] == "LogisticRegression":
                base_clf = LogisticRegression(**model_config["params"], random_state=42, n_jobs=-1)
            elif model_config["model"] == "RidgeClassifier":
                base_clf = RidgeClassifier(**model_config["params"], random_state=42)
            elif model_config["model"] == "LGBMClassifier":
                try:
                    from lightgbm import LGBMClassifier
                    base_clf = LGBMClassifier(**model_config["params"], random_state=42, verbosity=-1)
                except ImportError:
                    continue
            
            clf = CalibratedClassifierCV(base_clf, cv=3, method="isotonic")
            clf.fit(X_train_s, y_train)
            
            # Predict
            y_prob = clf.predict_proba(X_test_s)[:, 1]
            y_pred = (y_prob > 0.5).astype(int)
            
            # Metrics
            auc = roc_auc_score(y_test, y_prob)
            prec, rec, f1, _ = precision_recall_fscore_support(y_test, y_pred, average="binary", zero_division=0)
            brier = brier_score_loss(y_test, y_prob)
            
            # Precision at top 20%
            top_k = int(len(y_prob) * 0.2)
            top_idx = np.argsort(y_prob)[-top_k:]
            prec_at_20 = y_test[top_idx].mean() if top_k > 0 else 0
            
            fold_metrics.append({
                "fold": fold,
                "model": model_config["name"],
                "auc": auc,
                "precision": prec,
                "recall": rec,
                "f1": f1,
                "brier": brier,
                "prec_at_20": prec_at_20,
                "n_train": len(X_train),
                "n_test": len(X_test),
            })
            
            if auc > best_auc:
                best_auc = auc
                best_model = (clf, scaler)
            
            print(f"  Fold {fold} {model_config['name']}: AUC={auc:.3f} P={prec:.3f} R={rec:.3f} F1={f1:.3f} Brier={brier:.3f} P@20={prec_at_20:.3f}")
        
        if best_model:
            models.append(best_model)
    
    if not models:
        return {"error": "No valid folds"}
    
    # Average metrics
    avg_metrics = {k: np.mean([m[k] for m in fold_metrics if k in m]) for k in fold_metrics[0] if k != "fold" and k != "model"}
    print(f"\nAverage: AUC={avg_metrics.get('auc', 0):.3f} P@20={avg_metrics.get('prec_at_20', 0):.3f}")
    
    # Use last fold model for production (most recent data)
    best_model, best_scaler = models[-1]
    
    return {
        "model": best_model,
        "scaler": best_scaler,
        "feature_cols": feature_cols,
        "fold_metrics": fold_metrics,
        "avg_metrics": avg_metrics,
    }


def save_model(artifacts: dict, version: str = None):
    """Save model artifacts."""
    if version is None:
        version = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    out_dir = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
    out_dir.mkdir(exist_ok=True)
    
    model_path = out_dir / f"entry_filter_v{version}.pkl"
    with open(model_path, "wb") as f:
        pickle.dump({
            "model": artifacts["model"],
            "scaler": artifacts["scaler"],
            "feature_cols": artifacts["feature_cols"],
            "version": version,
            "metrics": artifacts["avg_metrics"],
        }, f)
    
    print(f"Saved model to {model_path}")
    return model_path


def load_model(version: str = "latest"):
    """Load model artifacts."""
    out_dir = Path("/Users/aryanagarwal/Documents/edge-bots/ml_models")
    if version == "latest":
        models = list(out_dir.glob("entry_filter_v*.pkl"))
        if not models:
            return None
        model_path = max(models, key=lambda p: p.stat().st_mtime)
    else:
        model_path = out_dir / f"entry_filter_v{version}.pkl"
    
    with open(model_path, "rb") as f:
        return pickle.load(f)


def predict_proba(model_artifacts: dict, features_df: pd.DataFrame) -> np.ndarray:
    """Predict probability of profitable entry."""
    feature_cols = model_artifacts["feature_cols"]
    X = features_df[feature_cols].fillna(0).values
    X_s = model_artifacts["scaler"].transform(X)
    return model_artifacts["model"].predict_proba(X_s)[:, 1]


def check_gates(artifacts: dict, config: dict = None) -> dict:
    """Check if model passes graduation gates."""
    config = config or CONFIG
    metrics = artifacts.get("avg_metrics", {})
    
    gates = {
        "auc": metrics.get("auc", 0) >= config["auc_gate"],
        "prec_at_20": metrics.get("prec_at_20", 0) >= config["prec_at_20_gate"],
        "brier": metrics.get("brier", 1) <= config["brier_gate"],
        "profit_factor": metrics.get("profit_factor", 0) >= config["profit_factor_gate"],
    }
    
    gates["all_passed"] = all(gates.values())
    return gates


if __name__ == "__main__":
    print("Loading parquet data...")
    funding_df, basis_df, spreads_df, hedges_df = load_parquet_data(30)
    print(f"Funding: {len(funding_df)}, Basis: {len(basis_df)}, Spreads: {len(spreads_df)}, Hedges: {len(hedges_df)}")
    
    print("\nExtracting labels from bot states...")
    trades_df = extract_labels_from_states()
    print(f"Trades: {len(trades_df)}")
    if not trades_df.empty:
        print(f"Positive rate: {(trades_df['pnl'] > 0).mean():.2%}")
        print(f"Bots: {trades_df['bot'].unique()}")
        print(f"Timeframes: {trades_df['timeframe'].unique()}")
    
    print("\nBuilding features...")
    features_df = build_features(funding_df, basis_df, None, spreads_df, hedges_df)
    print(f"Features: {features_df.shape}")
    
    print("\nMaking labels...")
    labeled = make_labels(trades_df, features_df)
    print(f"Labeled samples: {len(labeled)}")
    
    if labeled.empty:
        print("\nNo labeled samples - saving dummy model for pipeline structure")
        from sklearn.dummy import DummyClassifier
        dummy = DummyClassifier(strategy="prior")
        feature_cols = [c for c in features_df.columns if c != 'symbol']
        X_dummy = np.random.randn(100, len(feature_cols))
        y_dummy = np.random.randint(0, 2, 100)
        dummy.fit(X_dummy, y_dummy)
        
        artifacts = {
            "model": dummy,
            "scaler": StandardScaler().fit(np.random.randn(100, len(feature_cols))),
            "feature_cols": feature_cols,
            "fold_metrics": [],
            "avg_metrics": {"auc": 0.5, "prec_at_20": 0.0, "brier": 0.25, "profit_factor": 0.0},
        }
    else:
        print(f"Positive rate: {labeled['label'].mean():.2%}")
        print("\nRunning walk-forward training...")
        artifacts = walk_forward_train(labeled)
    
    if "error" not in artifacts:
        print("\nSaving model...")
        save_model(artifacts)
        
        # Check gates
        gates = check_gates(artifacts)
        print(f"\nGraduation Gates: {gates}")
        if gates.get("all_passed"):
            print("✓ All gates passed - model ready for production")
        else:
            print("✗ Gates not passed - model needs improvement")
    
    print("\nDone.")
