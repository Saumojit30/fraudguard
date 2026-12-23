"""Stream simulator primitives: pacing, percentiles, delayed labels.

Replay performance is labelled replay, never live: labels join
only after simulated chargeback maturation (PRD §14).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np
import pandas as pd

from fraudguard.policy.costs import APPROVE, CostParams, realized_cost

LABEL_MATURATION_DAYS = 45


class Pacer:
    """Token-bucket pacer: at most `rate` starts per second."""

    def __init__(self, rate_per_s: float) -> None:
        self.rate = rate_per_s
        self._tokens = 1.0
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self._tokens = min(
                self.rate, self._tokens + (now - self._last) * self.rate
            )
            self._last = now
            if self._tokens >= 1:
                self._tokens -= 1
                return
            delay = (1 - self._tokens) / self.rate
            self._tokens = 0
            self._last = now + delay
        await asyncio.sleep(delay)


def percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "mean": 0.0, "max": 0.0}
    arr = np.asarray(values, dtype=float)
    return {
        "p50": float(np.percentile(arr, 50)),
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
        "mean": float(arr.mean()),
        "max": float(arr.max()),
    }


@dataclass
class ReplayResult:
    transaction_id: str
    timestamp: pd.Timestamp
    amount: float
    label: int
    status: int
    client_ms: float
    server_ms: float | None = None
    decision: str | None = None
    probability: float | None = None
    degraded: bool = False


@dataclass
class RunSummary:
    target_rate: float
    workers: int
    rows: int
    duration_s: float
    results: list[ReplayResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        ok = [r for r in self.results if r.status == 200]
        errors: dict[str, int] = {}
        for r in self.results:
            if r.status != 200:
                errors[str(r.status)] = errors.get(str(r.status), 0) + 1
        decisions: dict[str, int] = {}
        for r in ok:
            decisions[str(r.decision)] = decisions.get(str(r.decision), 0) + 1
        return {
            "target_rate_rps": self.target_rate,
            "workers": self.workers,
            "rows": self.rows,
            "duration_s": round(self.duration_s, 2),
            "achieved_rate_rps": round(self.rows / self.duration_s, 2)
            if self.duration_s else 0.0,
            "errors": errors,
            "decision_counts": decisions,
            "degraded": sum(r.degraded for r in ok),
            "client_ms": percentiles([r.client_ms for r in ok]),
            "server_ms": percentiles(
                [r.server_ms for r in ok if r.server_ms is not None]
            ),
        }


def delayed_label_evaluation(
    results: list[ReplayResult],
    params: CostParams,
    as_of: pd.Timestamp,
    maturation_days: int = LABEL_MATURATION_DAYS,
) -> dict[str, object]:
    """Join labels only where decision time + maturation <= as_of."""
    matured = [
        r for r in results
        if r.status == 200
        and r.timestamp + timedelta(days=maturation_days) <= as_of
    ]
    excluded = len([r for r in results if r.status == 200]) - len(matured)
    if not matured:
        return {"matured_rows": 0, "excluded_immature": excluded}
    y = np.array([r.label for r in matured])
    decisions = np.array([r.decision for r in matured], dtype=object)
    amount = np.array([r.amount for r in matured], dtype=float)
    alerted = decisions != APPROVE
    return {
        "kind": "replay (delayed-label join, not live performance)",
        "maturation_days": maturation_days,
        "matured_rows": len(matured),
        "excluded_immature": excluded,
        "prevalence": float(y.mean()),
        "precision_at_alert": float(y[alerted].mean()) if alerted.any() else 0.0,
        "recall_at_alert": float((alerted & (y == 1)).sum() / max((y == 1).sum(), 1)),
        "cost_per_10k": float(
            realized_cost(decisions, y, amount, params).mean() * 10_000
        ),
    }
