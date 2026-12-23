"""Ranking metrics for candidate comparison (Tune split)."""

from __future__ import annotations

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score, roc_curve


def ranking_metrics(y_true: np.ndarray, scores: np.ndarray) -> dict[str, float]:
    y_true = np.asarray(y_true)
    scores = np.asarray(scores, dtype=float)
    fpr, tpr, _ = roc_curve(y_true, scores)
    recall_at_1pct_fpr = float(tpr[fpr <= 0.01].max()) if (fpr <= 0.01).any() else 0.0
    k = max(1, int(np.ceil(0.02 * len(y_true))))
    top_idx = np.argpartition(-scores, k - 1)[:k]
    return {
        "pr_auc": float(average_precision_score(y_true, scores)),
        "roc_auc": float(roc_auc_score(y_true, scores)),
        "recall_at_1pct_fpr": recall_at_1pct_fpr,
        "precision_top_2pct": float(y_true[top_idx].mean()),
        "prevalence": float(y_true.mean()),
        "positives": int(y_true.sum()),
        "rows": int(len(y_true)),
    }
