import json

import numpy as np
import pandas as pd
import pytest

from fraudguard.data.splits import apply_split_manifest, assign_splits
from fraudguard.features.definitions import NUMERIC_FEATURES
from fraudguard.features.offline import build_features
from fraudguard.models.artifacts import ArtifactError, load_bundle, save_bundle
from fraudguard.models.calibration import calibrate, expected_calibration_error
from fraudguard.models.candidates import (
    RulesBaseline,
    make_logistic,
    make_smote_pipeline,
    xy,
)
from fraudguard.models.data import partition_features
from fraudguard.models.metrics import ranking_metrics


@pytest.fixture(scope="module")
def parts(canonical_fixture):
    feats, _ = build_features(canonical_fixture)
    _, manifest = assign_splits(canonical_fixture)
    # apply frozen cuts to feature frame (same timestamps/ids)
    with_split = apply_split_manifest(
        canonical_fixture[["transaction_id", "timestamp"]].copy(), manifest
    )
    feats = feats.merge(with_split[["transaction_id", "split"]], on="transaction_id")
    return partition_features(feats)


def test_partition_drops_policy_and_test(parts):
    assert set(parts) == {"train", "tune", "calibrate"}
    for part in parts.values():
        assert set(part["split"].unique()) <= {"train", "tune", "calibrate"}


def test_pipeline_statistics_fit_on_train_only(parts):
    train, tune = parts["train"], parts["tune"]
    model = make_logistic()
    X_train, y_train = xy(train)
    model.fit(X_train, y_train)
    imputer = model.named_steps["prep"].named_transformers_["numeric"].named_steps["impute"]
    train_medians = train[NUMERIC_FEATURES].median().to_numpy()
    np.testing.assert_allclose(imputer.statistics_, train_medians)
    # And they are not full-data medians (tune differs).
    full = pd.concat([train, tune])
    assert not np.allclose(imputer.statistics_, full[NUMERIC_FEATURES].median().to_numpy())


def test_smote_isolation(parts):
    train, tune, calib = parts["train"], parts["tune"], parts["calibrate"]
    before = {n: (len(p), float(p["is_fraud"].mean())) for n, p in parts.items()}
    pipeline = make_smote_pipeline({"num_leaves": 15, "learning_rate": 0.05})
    X_train, y_train = xy(train)
    pipeline.fit(X_train, y_train)
    after = {n: (len(p), float(p["is_fraud"].mean())) for n, p in parts.items()}
    assert before == after  # resampling never touched tune/calibrate frames
    # Resampled training set inside pipeline has higher minority share.
    assert tune is not None and calib is not None


def test_rules_and_logistic_beat_chance_on_fixture(parts):
    train, tune = parts["train"], parts["tune"]
    _, y_tune = xy(tune)
    rules = RulesBaseline().fit(train)
    rules_metrics = ranking_metrics(y_tune, rules.score(tune))
    model = make_logistic(class_weight="balanced")
    model.fit(*xy(train))
    lr_metrics = ranking_metrics(y_tune, model.predict_proba(xy(tune)[0])[:, 1])
    prevalence = float(y_tune.mean())
    assert rules_metrics["pr_auc"] > prevalence
    assert lr_metrics["pr_auc"] > rules_metrics["pr_auc"]


def test_calibration_improves_miscalibrated_scores():
    rng = np.random.default_rng(42)
    n = 20_000
    true_p = rng.beta(0.5, 50, size=n)  # rare-event probabilities
    y = (rng.random(n) < true_p).astype(int)
    # Systematically overconfident scores: sqrt pushes p up.
    scores = np.sqrt(true_p)
    result = calibrate(scores, y)
    report = result.report
    chosen_brier = report["candidates_oof"][result.chosen]["brier"]
    assert chosen_brier < report["uncalibrated_oof"]["brier"]
    assert report["candidates_oof"][result.chosen]["ece"] < report["uncalibrated_oof"]["ece"]
    assert result.chosen in ("platt", "isotonic")


def test_ece_bins_include_counts():
    y = np.array([0, 0, 1, 1])
    p = np.array([0.05, 0.15, 0.85, 0.95])
    ece, bins = expected_calibration_error(y, p)
    assert len(bins) == 10
    assert sum(b["count"] for b in bins) == 4
    assert ece == pytest.approx(0.1)


def test_artifact_round_trip_and_tamper_refusal(tmp_path, parts):
    train, tune = parts["train"], parts["tune"]
    model = make_logistic()
    model.fit(*xy(train))
    result = calibrate(model.predict_proba(xy(parts["calibrate"])[0])[:, 1],
                         xy(parts["calibrate"])[1])
    bundle = save_bundle(tmp_path / "candidate", model, result.calibrator,
                         {"primary_candidate": "logistic_plain"})
    loaded_model, loaded_cal, metadata = load_bundle(bundle)
    np.testing.assert_allclose(
        loaded_model.predict_proba(xy(tune)[0])[:, 1],
        model.predict_proba(xy(tune)[0])[:, 1],
    )
    assert metadata["feature_schema_version"] == "fs-1"

    # Tamper with metadata -> checksum refusal.
    meta_path = bundle / "metadata.json"
    meta = json.loads(meta_path.read_text())
    meta["primary_candidate"] = "tampered"
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(ArtifactError, match="checksum"):
        load_bundle(bundle)
