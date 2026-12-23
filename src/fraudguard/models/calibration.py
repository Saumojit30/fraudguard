"""Probability calibration: Platt vs isotonic, CV-selected (PRD §8).

Selection uses 5-fold cross-validation inside the Calibrate split
(out-of-fold Brier), never the rows a calibrator was fit on. The
winner is refit on the full Calibrate split. Test-split calibration
claims belong to Change 4.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss
from sklearn.model_selection import StratifiedKFold

_EPS = 1e-6


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, _EPS, 1 - _EPS)
    return np.log(p / (1 - p))


class PlattCalibrator:
    def fit(self, scores: np.ndarray, y: np.ndarray) -> PlattCalibrator:
        self._model = LogisticRegression(C=1.0, max_iter=1000)
        self._model.fit(_logit(np.asarray(scores, dtype=float)).reshape(-1, 1), y)
        return self

    def predict(self, scores: np.ndarray) -> np.ndarray:
        return self._model.predict_proba(
            _logit(np.asarray(scores, dtype=float)).reshape(-1, 1)
        )[:, 1]


class IsotonicCalibrator:
    def fit(self, scores: np.ndarray, y: np.ndarray) -> IsotonicCalibrator:
        self._model = IsotonicRegression(out_of_bounds="clip")
        self._model.fit(np.asarray(scores, dtype=float), y)
        return self

    def predict(self, scores: np.ndarray) -> np.ndarray:
        return self._model.predict(np.asarray(scores, dtype=float))


CALIBRATORS = {"platt": PlattCalibrator, "isotonic": IsotonicCalibrator}


def expected_calibration_error(
    y: np.ndarray, p: np.ndarray, n_bins: int = 10
) -> tuple[float, list[dict[str, float]]]:
    """ECE over equal-width bins, with per-bin counts (empty bins shown)."""
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins: list[dict[str, float]] = []
    ece = 0.0
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (p >= lo) & (p < hi) if i < n_bins - 1 else (p >= lo) & (p <= hi)
        count = int(mask.sum())
        if count:
            mean_p = float(p[mask].mean())
            rate = float(y[mask].mean())
            ece += (count / len(y)) * abs(mean_p - rate)
        else:
            mean_p, rate = float("nan"), float("nan")
        bins.append(
            {"bin_lo": float(lo), "bin_hi": float(hi), "count": count,
             "mean_predicted": mean_p, "observed_rate": rate}
        )
    return float(ece), bins


@dataclass
class CalibrationResult:
    chosen: str
    calibrator: PlattCalibrator | IsotonicCalibrator
    report: dict[str, object]


def calibrate(scores: np.ndarray, y: np.ndarray, seed: int = 42) -> CalibrationResult:
    """CV-select Platt vs isotonic on Calibrate scores; refit winner."""
    scores = np.asarray(scores, dtype=float)
    y = np.asarray(y)
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)

    oof: dict[str, np.ndarray] = {name: np.zeros_like(scores) for name in CALIBRATORS}
    for fit_idx, hold_idx in skf.split(scores, y):
        for name, cls in CALIBRATORS.items():
            cal = cls().fit(scores[fit_idx], y[fit_idx])
            oof[name][hold_idx] = cal.predict(scores[hold_idx])

    def summarize(p: np.ndarray) -> dict[str, object]:
        ece, bins = expected_calibration_error(y, p)
        mask = (p >= 0.001) & (p <= 0.5)
        decision_ece, _ = (
            expected_calibration_error(y[mask], p[mask]) if mask.sum() else (float("nan"), [])
        )
        return {
            "brier": float(brier_score_loss(y, p)),
            "ece": ece,
            "decision_range_ece": decision_ece,
            "decision_range_rows": int(mask.sum()),
            "reliability_bins": bins,
        }

    report: dict[str, object] = {
        "rows": int(len(y)),
        "positives": int(y.sum()),
        "prevalence": float(y.mean()),
        "uncalibrated_oof": summarize(scores),
        "candidates_oof": {name: summarize(p) for name, p in oof.items()},
    }
    chosen = min(
        CALIBRATORS,
        key=lambda name: report["candidates_oof"][name]["brier"],  # type: ignore[index]
    )
    report["chosen"] = chosen
    report["selection_rule"] = "lowest 5-fold out-of-fold Brier inside Calibrate"
    calibrator = CALIBRATORS[chosen]().fit(scores, y)
    return CalibrationResult(chosen=chosen, calibrator=calibrator, report=report)
