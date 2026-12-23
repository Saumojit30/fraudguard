"""Evaluation computations: operating points, money, slices, bootstrap."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score, roc_curve

from fraudguard.policy.costs import (
    APPROVE,
    CostParams,
    decision_rates,
    realized_cost,
)


def operating_points(y: np.ndarray, p: np.ndarray) -> dict[str, object]:
    fpr, tpr, _ = roc_curve(y, p)
    out: dict[str, object] = {
        "pr_auc": float(average_precision_score(y, p)),
        "pr_auc_baseline_prevalence": float(np.mean(y)),
        "roc_auc": float(roc_auc_score(y, p)),
    }
    for target in (0.001, 0.005, 0.01):
        out[f"recall_at_fpr_{target}"] = float(tpr[fpr <= target].max())
    return out


def alert_metrics(y: np.ndarray, decisions: np.ndarray) -> dict[str, float]:
    alerted = decisions != APPROVE
    fraud = y == 1
    return {
        "alert_rate": float(alerted.mean()),
        "precision_at_alert": float(y[alerted].mean()) if alerted.any() else 0.0,
        "recall_at_alert": float((alerted & fraud).sum() / fraud.sum()),
        **{f"rate_{k.lower()}": v for k, v in decision_rates(decisions).items()},
    }


def money_table(
    strategies: dict[str, np.ndarray],
    y: np.ndarray,
    amount: np.ndarray,
    params: CostParams,
) -> dict[str, dict[str, float]]:
    table = {}
    for name, decisions in strategies.items():
        costs = realized_cost(decisions, y, amount, params)
        table[name] = {
            "cost_per_10k": float(costs.mean() * 10_000),
            "total_cost": float(costs.sum()),
        }
    return table


def slices(
    df: pd.DataFrame, y: np.ndarray, decisions: np.ndarray
) -> dict[str, list[dict[str, object]]]:
    """Decision/recall/precision per slice; small slices flagged by count."""
    alerted = decisions != APPROVE
    frame = pd.DataFrame(
        {
            "y": y,
            "alerted": alerted,
            "amount_band": pd.cut(
                df["amount"], bins=[0, 25, 100, 500, np.inf],
                labels=["<25", "25-100", "100-500", ">500"],
            ).astype(str),
            "channel": df["channel"].astype(str),
            "merchant_category": df["merchant_category"].astype(str),
            "night": np.where(df["is_night"] == 1, "night", "day"),
            "history_depth_band": pd.cut(
                df["history_depth"], bins=[-1, 0, 20, np.inf],
                labels=["0", "1-20", ">20"],
            ).astype(str),
            "merchant_novelty": np.where(df["merchant_novelty"] == 1, "new", "seen"),
        }
    )
    result: dict[str, list[dict[str, object]]] = {}
    for column in frame.columns:
        if column in ("y", "alerted"):
            continue
        rows = []
        for value, group in frame.groupby(column, observed=True):
            fraud = group["y"] == 1
            rows.append(
                {
                    "slice": str(value),
                    "rows": int(len(group)),
                    "fraud_rate": float(group["y"].mean()),
                    "alert_rate": float(group["alerted"].mean()),
                    "recall_at_alert": (
                        float((group["alerted"] & fraud).sum() / fraud.sum())
                        if fraud.any() else float("nan")
                    ),
                    "precision_at_alert": (
                        float(group.loc[group["alerted"], "y"].mean())
                        if group["alerted"].any() else float("nan")
                    ),
                }
            )
        result[column] = rows
    return result


def _weighted_average_precision(
    y_sorted: np.ndarray, weights_sorted: np.ndarray
) -> float:
    """AP with rows pre-sorted by descending score (bootstrap-fast)."""
    tp = np.cumsum(weights_sorted * y_sorted)
    fp = np.cumsum(weights_sorted * (1 - y_sorted))
    precision = tp / np.maximum(tp + fp, 1e-12)
    positives = tp[-1]
    if positives == 0:
        return float("nan")
    recall_gain = (weights_sorted * y_sorted) / positives
    return float(np.sum(precision * recall_gain))


def cluster_bootstrap(
    card_token: np.ndarray,
    y: np.ndarray,
    p: np.ndarray,
    cost_policy: np.ndarray,
    cost_baseline: np.ndarray,
    n_resamples: int = 500,
    seed: int = 42,
) -> dict[str, object]:
    """Cluster bootstrap by card for PR-AUC and cost-difference CIs.

    Resamples cards with replacement; row weights = card multiplicity.
    Savings per 10k = (baseline - policy) mean cost * 10k.
    """
    rng = np.random.default_rng(seed)
    cards, card_index = np.unique(card_token, return_inverse=True)
    order = np.argsort(-p)
    y_sorted = y[order].astype(float)
    card_sorted = card_index[order]
    savings_per_row = (cost_baseline - cost_policy) * 10_000

    pr_aucs = np.empty(n_resamples)
    savings = np.empty(n_resamples)
    for i in range(n_resamples):
        sampled = rng.integers(0, len(cards), size=len(cards))
        multiplicity = np.bincount(sampled, minlength=len(cards)).astype(float)
        w = multiplicity[card_index]
        pr_aucs[i] = _weighted_average_precision(y_sorted, multiplicity[card_sorted])
        savings[i] = float(np.sum(w * savings_per_row) / np.sum(w))

    def ci(values: np.ndarray) -> dict[str, float]:
        return {
            "mean": float(np.nanmean(values)),
            "ci_lo": float(np.nanpercentile(values, 2.5)),
            "ci_hi": float(np.nanpercentile(values, 97.5)),
        }

    return {
        "n_resamples": n_resamples,
        "n_cards": int(len(cards)),
        "pr_auc": ci(pr_aucs),
        "savings_per_10k": ci(savings),
    }
