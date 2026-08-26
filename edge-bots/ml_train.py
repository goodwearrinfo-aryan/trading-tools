"""ML Walk-Forward Training Script — Production Ready with MPS GPU."""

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

# PyTorch with MPS GPU acceleration
try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    TORCH_AVAILABLE = True
    MPS_AVAILABLE = torch.backends.mps.is_available()
    DEVICE = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
except ImportError:
    TORCH_AVAILABLE = False
    MPS_AVAILABLE = False
    DEVICE = "cpu"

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

# Add PyTorch MPS GPU model if available
try:
    import torch
    TORCH_AVAILABLE = True
    MPS_AVAILABLE = torch.backends.mps.is_available()
except ImportError:
    TORCH_AVAILABLE = False
    MPS_AVAILABLE = False

if TORCH_AVAILABLE and MPS_AVAILABLE:
    MODEL_PROGRESSION.append({
        "name": "v4_pytorch_mps", 
        "model": "PyTorchMPS", 
        "params": {
            "hidden_dims": [128, 64, 32],
            "dropout": 0.3,
            "lr": 0.001,
            "epochs": 10,
            "batch_size": 128,
        },
        "min_labels": 500,
        "skip_during_walk_forward": True,
    })


# PyTorch MPS Neural Network
if TORCH_AVAILABLE:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    
    class PyTorchMPSModel(nn.Module):
        def __init__(self, input_dim, hidden_dims=[256, 128, 64], dropout=0.3):
            super().__init__()
            layers = []
            prev_dim = input_dim
            for h_dim in hidden_dims:
                layers.append(nn.Linear(prev_dim, h_dim))
                layers.append(nn.BatchNorm1d(h_dim))
                layers.append(nn.ReLU())
                layers.append(nn.Dropout(dropout))
                prev_dim = h_dim
            layers.append(nn.Linear(prev_dim, 1))
            layers.append(nn.Sigmoid())
            self.net = nn.Sequential(*layers)
        
        def forward(self, x):
            return self.net(x).squeeze(-1)
        
        def predict_proba(self, X):
            """sklearn-compatible predict_proba method."""
            self.eval()
            with torch.no_grad():
                X_t = torch.from_numpy(X.astype(np.float32)).to(DEVICE)
                probs = self(X_t).cpu().numpy()
            # Return as [prob_class_0, prob_class_1] for sklearn compatibility
            return np.column_stack([1 - probs, probs])


def train_pytorch_model(X_train, y_train, X_val, y_val, params, device):
    """Train PyTorch model with early stopping."""
    input_dim = X_train.shape[1]
    model = PyTorchMPSModel(input_dim, params["hidden_dims"], params["dropout"]).to(device)
    
    criterion = nn.BCELoss()
    optimizer = optim.Adam(model.parameters(), lr=params["lr"], weight_decay=1e-5)
    scheduler = optim.lr_scheduler.ReduceLROnPlateau(optimizer, patience=5, factor=0.5)
    
    X_train_t = torch.from_numpy(X_train.astype(np.float32)).to(device)
    y_train_t = torch.from_numpy(y_train.astype(np.float32)).to(device)
    X_val_t = torch.from_numpy(X_val.astype(np.float32)).to(device)
    y_val_t = torch.from_numpy(y_val.astype(np.float32)).to(device)
    
    train_dataset = torch.utils.data.TensorDataset(X_train_t, y_train_t)
    train_loader = torch.utils.data.DataLoader(train_dataset, batch_size=params["batch_size"], shuffle=True)
    
    best_val_loss = float('inf')
    patience = 10
    patience_counter = 0
    best_state = None
    
    model.train()
    for epoch in range(params["epochs"]):
        epoch_loss = 0
        for batch_X, batch_y in train_loader:
            optimizer.zero_grad()
            outputs = model(batch_X)
            loss = criterion(outputs, batch_y)
            loss.backward()
            optimizer.step()
            epoch_loss += loss.item()
        
        # Validation
        model.eval()
        with torch.no_grad():
            val_outputs = model(X_val_t)
            val_loss = criterion(val_outputs, y_val_t).item()
        
        scheduler.step(val_loss)
        
        if val_loss < best_val_loss:
            best_val_loss = val_loss
            patience_counter = 0
            best_state = model.state_dict().copy()
        else:
            patience_counter += 1
            if patience_counter >= patience:
                break
    
    # Load best state
    model.load_state_dict(best_state)
    return model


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
            # Skip models marked to skip during walk_forward
            if model_config.get("skip_during_walk_forward", False):
                continue
                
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
            elif model_config["model"] == "PyTorchMPS":
                if not (TORCH_AVAILABLE and MPS_AVAILABLE):
                    continue
                # Split train further for validation
                val_size = int(len(X_train_s) * 0.2)
                X_train_f, X_val_f = X_train_s[:-val_size], X_train_s[-val_size:]
                y_train_f, y_val_f = y_train[:-val_size], y_train[-val_size:]
                
                model = train_pytorch_model(X_train_f, y_train_f, X_val_f, y_val_f, 
                                           model_config["params"], DEVICE)
                base_clf = None  # We'll handle prediction differently
            
            if model_config["model"] == "PyTorchMPS":
                # PyTorch model prediction
                model.eval()
                with torch.no_grad():
                    X_test_t = torch.from_numpy(X_test_s.astype(np.float32)).to(DEVICE)
                    y_prob = model(X_test_t).cpu().numpy()
                y_pred = (y_prob > 0.5).astype(int)
            else:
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
                if model_config["model"] == "PyTorchMPS":
                    best_model = (model, scaler)
                else:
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
    model = model_artifacts["model"]
    
    # Handle PyTorch model
    if hasattr(model, 'net') or hasattr(model, 'forward'):
        # PyTorch model - may not need scaling
        scaler = model_artifacts.get("scaler")
        if scaler is not None:
            X_s = scaler.transform(X)
        else:
            X_s = X
        with torch.no_grad():
            X_t = torch.from_numpy(X_s.astype(np.float32)).to(DEVICE)
            return model(X_t).cpu().numpy()
    else:
        # Sklearn model
        X_s = model_artifacts["scaler"].transform(X)
        return model.predict_proba(X_s)[:, 1]


def check_gates(artifacts: dict, config: dict = None) -> dict:
    """Check if model passes graduation gates."""
    config = config or CONFIG
    metrics = artifacts.get("avg_metrics", {})
    
    gates = {
        "auc": metrics.get("auc", 0) >= config["auc_gate"],
        "prec_at_20": metrics.get("prec_at_20", 0) >= config["prec_at_20_gate"],
        "brier": metrics.get("brier", 1) <= config["brier_gate"],
        "calibration": metrics.get("calibration", 0) <= config["calibration_gate"],
        "profit_factor": metrics.get("profit_factor", 0) >= config["profit_factor_gate"],
    }
    gates["all_passed"] = all(gates.values())
    return gates


# Backward compatibility functions
def load_parquet_data(days: int = 30):
    """Load parquet data from signal panel."""
    from ml_features import load_parquet_data
    return load_parquet_data(days)


def extract_labels_from_states():
    from ml_features import extract_labels_from_states
    return extract_labels_from_states()


def build_features(*args, **kwargs):
    from ml_features import build_features
    return build_features(*args, **kwargs)


def make_labels(*args, **kwargs):
    from ml_features import make_labels
    return make_labels(*args, **kwargs)


if __name__ == "__main__":
    # Test
    print("ML Training module loaded")
    print(f"TORCH_AVAILABLE: {TORCH_AVAILABLE}")
    print(f"MPS_AVAILABLE: {MPS_AVAILABLE}")
    print(f"DEVICE: {DEVICE}")
    print(f"Models: {[m['name'] for m in MODEL_PROGRESSION]}")