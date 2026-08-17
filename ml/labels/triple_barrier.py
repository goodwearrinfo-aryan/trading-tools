"""Triple Barrier Labeling for financial time series."""
import pandas as pd
import numpy as np
from numba import njit


@njit
def _apply_triple_barrier(close, tp, sl, horizon):
    """Numba-accelerated triple barrier labeling.
    
    Returns:
        1: TP hit first
        0: SL hit first
       -1: Timeout (neither hit within horizon)
    """
    n = len(close)
    labels = np.full(n, -1, dtype=np.int8)
    
    for i in range(n - horizon):
        entry = close[i]
        tp_price = entry * (1 + tp)
        sl_price = entry * (1 - sl)
        
        hit = 0
        for j in range(1, horizon + 1):
            if i + j >= n:
                break
            price = close[i + j]
            if price >= tp_price:
                labels[i] = 1
                hit = 1
                break
            elif price <= sl_price:
                labels[i] = 0
                hit = 1
                break
        if hit == 0:
            labels[i] = -1
    
    return labels


class TripleBarrierLabeler:
    def __init__(self, tp_mult: float = 0.03, sl_mult: float = 0.03, horizon_bars: int = 32):
        self.tp_mult = tp_mult
        self.sl_mult = sl_mult
        self.horizon_bars = horizon_bars
    
    def get_labels(self, close: pd.Series) -> pd.Series:
        """Generate triple barrier labels."""
        labels = _apply_triple_barrier(
            close.values.astype(np.float64),
            self.tp_mult,
            self.sl_mult,
            self.horizon_bars
        )
        return pd.Series(labels, index=close.index, name="label")
    
    def get_label_distribution(self, labels: pd.Series) -> dict:
        """Get distribution of labels."""
        counts = labels.value_counts()
        total = len(labels)
        dist = {}
        for lbl in [1, 0, -1]:
            cnt = counts.get(lbl, 0)
            dist[lbl] = {"count": int(cnt), "pct": cnt / total * 100}
        
        # Binary distribution (TP vs SL, excluding timeout)
        binary = labels[labels != -1]
        if len(binary) > 0:
            tp_cnt = (binary == 1).sum()
            sl_cnt = (binary == 0).sum()
            dist["binary"] = {
                "tp": int(tp_cnt),
                "sl": int(sl_cnt),
                "tp_pct": tp_cnt / len(binary) * 100,
                "sl_pct": sl_cnt / len(binary) * 100
            }
        return dist
    
    def add_meta_labels(self, labels: pd.Series, close: pd.Series) -> pd.DataFrame:
        """Add meta-labels: returns at horizon, max favorable/adverse excursion."""
        horizon = self.horizon_bars
        n = len(close)
        
        ret_horizon = np.full(n, np.nan)
        mfe = np.full(n, np.nan)  # Max Favorable Excursion
        mae = np.full(n, np.nan)  # Max Adverse Excursion
        
        for i in range(n - horizon):
            entry = close.iloc[i]
            future = close.iloc[i+1:i+1+horizon]
            
            ret_horizon[i] = (future.iloc[-1] - entry) / entry
            mfe[i] = (future.max() - entry) / entry
            mae[i] = (future.min() - entry) / entry
        
        meta = pd.DataFrame({
            "label": labels,
            "ret_horizon": ret_horizon,
            "mfe": mfe,
            "mae": mae
        }, index=close.index)
        
        return meta


def get_sample_weights(labels: pd.Series, close: pd.Series, span: int = 100) -> pd.Series:
    """Compute sample weights based on label uniqueness and return volatility."""
    # Weight by inverse label frequency
    label_counts = labels.value_counts()
    inv_freq = 1 / label_counts[labels]
    
    # Weight by return volatility (downweight low-info periods)
    ret = close.pct_change()
    vol = ret.rolling(span).std()
    vol_weight = 1 / (1 + vol * 100)
    vol_weight = vol_weight.fillna(vol_weight.median())
    
    weights = inv_freq * vol_weight
    weights = weights / weights.mean()  # normalize
    
    return weights


if __name__ == "__main__":
    # Test
    np.random.seed(42)
    n = 1000
    close = pd.Series(50000 * np.exp(np.cumsum(np.random.randn(n) * 0.01)))
    
    labeler = TripleBarrierLabeler(tp_mult=0.03, sl_mult=0.03, horizon_bars=32)
    labels = labeler.get_labels(close)
    dist = labeler.get_label_distribution(labels)
    
    print("Label Distribution:")
    for k, v in dist.items():
        if k == "binary":
            print(f"  Binary: TP={v['tp_pct']:.1f}% SL={v['sl_pct']:.1f}%")
        else:
            print(f"  {k}: {v['count']} ({v['pct']:.1f}%)")
    
    meta = labeler.add_meta_labels(labels, close)
    print(f"\nMeta shape: {meta.shape}")
    print(meta.head())