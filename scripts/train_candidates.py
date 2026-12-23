"""Train Change 3 candidates and calibrate the winner.

Usage: .venv/bin/python scripts/train_candidates.py [--trials 30]

Train fits, Tune selects, Calibrate calibrates. Policy/Test are
never loaded (models.data). Writes artifacts/runs/*.json and a
checksum-verified artifacts/candidate-<run_id>/ bundle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import imblearn
import joblib
import lightgbm
import sklearn

from fraudguard.features.definitions import FEATURE_COLUMNS
from fraudguard.models.artifacts import load_bundle, save_bundle
from fraudguard.models.calibration import calibrate
from fraudguard.models.candidates import (
    RANDOM_STATE,
    LightGBMCandidate,
    RulesBaseline,
    logistic_coefficients,
    make_logistic,
    make_smote_pipeline,
    sample_search_space,
    train_lightgbm,
    xy,
)
from fraudguard.models.data import load_training_partitions
from fraudguard.models.metrics import ranking_metrics


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _versions() -> dict[str, str]:
    return {
        "scikit-learn": sklearn.__version__,
        "lightgbm": lightgbm.__version__,
        "imbalanced-learn": imblearn.__version__,
        "joblib": joblib.__version__,
        "pandas": pd.__version__,
        "numpy": np.__version__,
    }


def permutation_importance(predict, df: pd.DataFrame, seed: int = RANDOM_STATE) -> dict[str, float]:
    sample = df.sample(n=min(50_000, len(df)), random_state=seed).reset_index(drop=True)
    _, y = xy(sample)
    baseline = ranking_metrics(y, predict(sample))["pr_auc"]
    rng = np.random.default_rng(seed)
    drops: dict[str, float] = {}
    for col in FEATURE_COLUMNS:
        shuffled = sample.copy()
        shuffled[col] = rng.permutation(shuffled[col].to_numpy())
        drops[col] = baseline - ranking_metrics(y, predict(shuffled))["pr_auc"]
    return dict(sorted(drops.items(), key=lambda kv: -kv[1]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=30)
    parser.add_argument("--data-dir", default="data/processed")
    parser.add_argument("--artifacts-dir", default="artifacts")
    args = parser.parse_args()

    parts = load_training_partitions(args.data_dir)
    train, tune, calib = parts["train"], parts["tune"], parts["calibrate"]
    for name, part in parts.items():
        print(f"{name}: {len(part)} rows, {int(part['is_fraud'].sum())} fraud")
    _, y_tune = xy(tune)

    manifest = json.loads((Path(args.data_dir) / "split_manifest.json").read_text())
    report = json.loads((Path(args.data_dir) / "feature_build_report.json").read_text())
    provenance = {
        "seed": RANDOM_STATE,
        "git_sha": _git_sha(),
        "dataset_hash": report["dataset_hash"],
        "split_cuts": manifest["cut_timestamps"],
        "versions": _versions(),
        "created_at": datetime.now(UTC).isoformat(),
    }
    runs_dir = Path(args.artifacts_dir) / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    records: dict[str, dict[str, object]] = {}

    def record(name: str, config: object, metrics: dict, wall: float, extra=None) -> None:
        rec = {
            "candidate": name, "config": config, "tune_metrics": metrics,
            "wall_seconds": round(wall, 2), **provenance, **(extra or {}),
        }
        records[name] = rec
        (runs_dir / f"{name}.json").write_text(json.dumps(rec, indent=2, default=str) + "\n")
        print(f"{name}: PR-AUC {metrics['pr_auc']:.4f} ROC-AUC {metrics['roc_auc']:.4f} "
              f"R@1%FPR {metrics['recall_at_1pct_fpr']:.4f} "
              f"P@top2% {metrics['precision_top_2pct']:.4f} ({wall:.1f}s)")

    # Rules baseline
    t0 = time.perf_counter()
    rules = RulesBaseline().fit(train)
    record("rules", {"amount_ratio_threshold": rules.amount_ratio_threshold,
                     "log_amount_threshold": rules.log_amount_threshold,
                     "weights": rules.weights},
           ranking_metrics(y_tune, rules.score(tune)), time.perf_counter() - t0)

    # Logistic regression variants
    lr_models = {}
    for cw in (None, "balanced"):
        name = f"logistic_{cw or 'plain'}"
        t0 = time.perf_counter()
        model = make_logistic(class_weight=cw)
        X_train, y_train = xy(train)
        model.fit(X_train, y_train)
        lr_models[name] = model
        record(name, {"class_weight": cw, "C": 1.0},
               ranking_metrics(y_tune, model.predict_proba(xy(tune)[0])[:, 1]),
               time.perf_counter() - t0,
               extra={"coefficients": logistic_coefficients(model)})

    # LightGBM bounded search
    trials = sample_search_space(args.trials, train)
    trial_log = []
    best: tuple[LightGBMCandidate, dict] | None = None
    for i, params in enumerate(trials):
        candidate, metrics, wall = train_lightgbm(train, tune, params)
        trial_log.append({"trial": i, "params": params, "tune_metrics": metrics,
                          "best_iteration": candidate.best_iteration,
                          "wall_seconds": round(wall, 2)})
        (runs_dir / "lightgbm_trials.json").write_text(
            json.dumps(trial_log, indent=2, default=str) + "\n"
        )
        print(f"  trial {i}: PR-AUC {metrics['pr_auc']:.4f} "
              f"spw={params['scale_pos_weight']:.1f} leaves={params['num_leaves']} "
              f"iter={candidate.best_iteration} ({wall:.1f}s)")
        if best is None or metrics["pr_auc"] > best[1]["pr_auc"]:
            best = (candidate, metrics)
    assert best is not None
    lgb_candidate, lgb_metrics = best
    record("lightgbm", {"params": lgb_candidate.params,
                        "best_iteration": lgb_candidate.best_iteration,
                        "trials": trial_log},
           lgb_metrics, sum(t["wall_seconds"] for t in trial_log))

    # SMOTE ablation (pre-registered expectation: hurts)
    t0 = time.perf_counter()
    smote = make_smote_pipeline(lgb_candidate.params)
    X_train, y_train = xy(train)
    smote.fit(X_train, y_train)
    record("smote_ablation",
           {"sampling_strategy": 0.1, "base_params": lgb_candidate.params,
            "expectation": "worse precision/calibration than primary (PRD 7.1)"},
           ranking_metrics(y_tune, smote.predict_proba(xy(tune)[0])[:, 1]),
           time.perf_counter() - t0)

    # Primary selection by Tune PR-AUC among LR variants + LightGBM
    contenders = {name: records[name]["tune_metrics"]["pr_auc"]  # type: ignore[index]
                  for name in (*lr_models, "lightgbm")}
    primary_name = max(contenders, key=lambda n: contenders[n])
    print(f"\nPrimary candidate: {primary_name} (Tune PR-AUC {contenders[primary_name]:.4f})")
    if primary_name == "lightgbm":
        primary_model: object = lgb_candidate
        predict = lgb_candidate.predict_score
    else:
        primary_model = lr_models[primary_name]
        predict = lambda df: primary_model.predict_proba(xy(df)[0])[:, 1]  # noqa: E731

    # Calibration on Calibrate split
    calib_scores = predict(calib)
    _, y_calib = xy(calib)
    result = calibrate(calib_scores, y_calib)
    print(f"Calibrator chosen: {result.chosen} "
          f"(OOF Brier platt={result.report['candidates_oof']['platt']['brier']:.6f} "  # type: ignore[index]
          f"isotonic={result.report['candidates_oof']['isotonic']['brier']:.6f}, "  # type: ignore[index]
          f"uncalibrated={result.report['uncalibrated_oof']['brier']:.6f})")  # type: ignore[index]

    # Importance sanity
    importance = permutation_importance(predict, tune)
    total_drop = sum(max(v, 0.0) for v in importance.values())
    top = next(iter(importance.items()))
    print(f"Top permutation feature: {top[0]} drop={top[1]:.4f} "
          f"({top[1] / total_drop:.1%} of total positive drop)")

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + hashlib.sha256(
        json.dumps(contenders, sort_keys=True).encode()
    ).hexdigest()[:8]
    metadata = {
        "run_id": run_id,
        "primary_candidate": primary_name,
        "feature_columns": FEATURE_COLUMNS,
        "tune_metrics": records[primary_name]["tune_metrics"],
        "calibration": result.report,
        "permutation_importance_tune_sample": importance,
        **provenance,
    }
    bundle = save_bundle(
        Path(args.artifacts_dir) / f"candidate-{run_id}",
        primary_model, result.calibrator, metadata,
    )
    load_bundle(bundle)  # verify round-trip + checksums
    print(f"Artifact bundle saved and verified: {bundle}")
    (runs_dir / "summary.json").write_text(
        json.dumps({"run_id": run_id, "primary": primary_name,
                    "contenders_tune_pr_auc": contenders,
                    "calibrator": result.chosen, **provenance},
                   indent=2, default=str) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
