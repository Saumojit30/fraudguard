"""Drift monitoring: PSI vs a frozen training reference (Change 7).

PSI = sum((actual - expected) * ln(actual / expected)) over bins,
with epsilon smoothing. Bands: <0.1 stable, 0.1-0.2 warn,
>0.2 alarm. Below MIN_SAMPLES scored requests the honest answer
is insufficient_data, not a noisy number.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from typing import Any

MIN_SAMPLES = 200
WARN_PSI = 0.1
ALARM_PSI = 0.2
_EPS = 1e-4

DRIFT_FEATURES = (
    "fraud_probability",
    "log_amount",
    "velocity_sum_24h",
    "amount_ratio_to_prior_median",
    "geo_velocity_kmh",
)


def psi(expected: list[float], actual: list[float]) -> float:
    """Population Stability Index between two proportion vectors."""
    total = 0.0
    for e, a in zip(expected, actual, strict=True):
        e = max(e, _EPS)
        a = max(a, _EPS)
        total += (a - e) * math.log(a / e)
    return total


def band(value: float) -> str:
    if value > ALARM_PSI:
        return "alarm"
    if value > WARN_PSI:
        return "warn"
    return "stable"


def bin_proportions(values: list[float], edges: list[float]) -> list[float]:
    """Proportion of values in each bin defined by inner edges.

    NaN values are dropped (cold-start features); the caller
    reports the effective sample size.
    """
    counts = [0] * (len(edges) + 1)
    n = 0
    for v in values:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        n += 1
        idx = 0
        while idx < len(edges) and v > edges[idx]:
            idx += 1
        counts[idx] += 1
    if n == 0:
        return [0.0] * len(counts)
    return [c / n for c in counts]


class DriftMonitor:
    """Bounded in-process ring buffer of scored feature vectors."""

    def __init__(self, reference: dict[str, Any] | None, capacity: int = 5000):
        self.reference = reference
        self._rows: deque[dict[str, float]] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def record(self, features: dict[str, float]) -> None:
        with self._lock:
            self._rows.append(
                {k: float(features[k]) for k in DRIFT_FEATURES if k in features}
            )

    def report(self) -> dict[str, Any]:
        with self._lock:
            rows = list(self._rows)
        if self.reference is None:
            return {"status": "no_reference", "samples": len(rows)}
        if len(rows) < MIN_SAMPLES:
            return {
                "status": "insufficient_data",
                "samples": len(rows),
                "min_samples": MIN_SAMPLES,
            }
        out: dict[str, Any] = {
            "status": "ok",
            "samples": len(rows),
            "reference_bundle": self.reference.get("bundle_run_id"),
            "features": {},
        }
        worst = "stable"
        for name, ref in self.reference["features"].items():
            values = [r[name] for r in rows if name in r]
            actual = bin_proportions(values, ref["edges"])
            value = psi(ref["expected"], actual)
            b = band(value)
            if b == "alarm" or (b == "warn" and worst == "stable"):
                worst = b
            out["features"][name] = {
                "psi": round(value, 4),
                "band": b,
                "samples": len(values),
            }
        out["worst_band"] = worst
        return out
