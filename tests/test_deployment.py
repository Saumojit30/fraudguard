"""Change 7: drift PSI, shadow scoring, erasure, promotion gate,
Postgres store parity (CI only, skipped without a test database).
"""

import json
import math
import os

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from fraudguard.api.app import ApiConfig, create_app
from fraudguard.features.definitions import FEATURE_COLUMNS
from fraudguard.models.artifacts import save_bundle
from fraudguard.models.calibration import PlattCalibrator
from fraudguard.models.candidates import train_lightgbm
from fraudguard.monitoring import DriftMonitor, band, bin_proportions, psi
from fraudguard.policy.costs import CostParams
from fraudguard.promotion import evaluate_gate, promote, rollback

API_KEY = "test-key"


def _frame(n=2000, seed=42, amount_shift=0.0):
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.1).astype(int)
    df = pd.DataFrame({c: rng.normal(size=n) for c in FEATURE_COLUMNS})
    df["merchant_category"] = rng.choice(["shopping_net", "grocery_pos"], size=n)
    df["channel"] = rng.choice(["online", "pos"], size=n)
    df["log_amount"] = 3 + amount_shift + y * 3 + rng.normal(size=n) * 0.5
    df["amount"] = np.exp(df["log_amount"])
    df["is_fraud"] = y
    return df


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("deploy")
    train, tune = _frame(seed=1), _frame(seed=2)
    model, _, _ = train_lightgbm(train, tune, {"learning_rate": 0.1, "num_leaves": 15})
    cal = PlattCalibrator().fit(
        model.predict_score(tune), tune["is_fraud"].to_numpy()
    )
    champion = save_bundle(tmp / "champion", model, cal, {"run_id": "champ-1"})
    challenger = save_bundle(tmp / "challenger", model, cal, {"run_id": "chall-1"})
    policy = {
        "policy_version": "pol-test",
        "cost_params": CostParams().to_dict(),
        "multipliers": {"review": 1.0, "block": 1.0},
        "caps": {"review": 0.5, "block": 0.5},
    }
    policy_path = tmp / "policy.json"
    policy_path.write_text(json.dumps(policy))
    return {
        "champion": str(champion),
        "challenger": str(challenger),
        "policy": policy,
        "policy_path": str(policy_path),
        "tmp": tmp,
    }


def _client(bundles, tmp_path, **overrides):
    config = ApiConfig(
        api_key=API_KEY,
        bundle_dir=bundles["champion"],
        policy_path=bundles["policy_path"],
        db_path=str(tmp_path / "test.db"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        **overrides,
    )
    app = create_app(config)
    return TestClient(app), app


def _payload(**overrides):
    base = {
        "transaction_id": "txn_1",
        "card_token": "ct_test",
        "timestamp": "2020-11-14T02:13:00Z",
        "amount": 485.50,
        "currency": "USD",
        "merchant_id": "m_1",
        "merchant_category": "shopping_net",
        "merchant_lat": 40.71,
        "merchant_long": -74.0,
    }
    return {**base, **overrides}


# --- PSI math -------------------------------------------------------

def test_psi_hand_computed():
    # expected [0.5, 0.5], actual [0.25, 0.75]
    expected = (0.25 - 0.5) * math.log(0.5) + (0.75 - 0.5) * math.log(1.5)
    assert psi([0.5, 0.5], [0.25, 0.75]) == pytest.approx(expected)
    assert psi([0.5, 0.5], [0.5, 0.5]) == pytest.approx(0.0)
    assert band(0.05) == "stable" and band(0.15) == "warn" and band(0.3) == "alarm"
    assert bin_proportions([1, 2, 3, 4], [2.5]) == [0.5, 0.5]
    assert bin_proportions([float("nan"), 1.0], [2.5]) == [1.0, 0.0]


def test_drift_monitor_insufficient_then_alarm():
    reference = {
        "bundle_run_id": "ref-1",
        "features": {
            "log_amount": {"edges": [3.0], "expected": [0.5, 0.5]},
        },
    }
    monitor = DriftMonitor(reference)
    monitor.record({"log_amount": 9.0})
    assert monitor.report()["status"] == "insufficient_data"
    for _ in range(300):
        monitor.record({"log_amount": 9.0})
    report = monitor.report()
    assert report["status"] == "ok"
    assert report["features"]["log_amount"]["band"] == "alarm"
    assert report["worst_band"] == "alarm"
    assert DriftMonitor(None).report()["status"] == "no_reference"


# --- Shadow scoring + erasure + drift endpoint ----------------------

def test_shadow_scoring_and_erasure(bundles, tmp_path):
    client, app = _client(
        bundles, tmp_path, challenger_bundle_dir=bundles["challenger"]
    )
    h = {"X-API-Key": API_KEY}
    r = client.post("/v1/score", json=_payload(), headers=h)
    assert r.status_code == 200
    assert r.json()["model_version"] == "champ-1"  # champion governs
    client.post(
        "/v1/score",
        json=_payload(transaction_id="txn_2", card_token="ct_other"),
        headers=h,
    )
    summary = client.get("/v1/metrics/summary", headers=h).json()
    assert summary["shadow"]["configured"] is True
    assert summary["shadow"]["scored"] == 2
    assert summary["shadow"]["divergence_rate"] == 0.0  # same model

    drift = client.get("/v1/metrics/drift", headers=h).json()
    assert drift["status"] in ("insufficient_data", "no_reference")
    assert client.get("/v1/metrics/drift").status_code == 401

    erased = client.delete("/v1/cards/ct_test", headers=h)
    assert erased.status_code == 200
    deleted = erased.json()["deleted"]
    assert deleted["transaction_history"] == 1
    assert deleted["decisions"] == 1
    prior = app.state.history.prior(
        "ct_other", pd.Timestamp("2021-01-01", tz="UTC"), window_days=3650
    )
    assert len(prior) == 1  # other card untouched
    assert client.delete("/v1/cards/ct_test").status_code == 401


def test_broken_challenger_does_not_block_scoring(bundles, tmp_path):
    client, _ = _client(
        bundles, tmp_path, challenger_bundle_dir=str(tmp_path / "missing")
    )
    h = {"X-API-Key": API_KEY}
    assert client.get("/health/ready").status_code == 200
    r = client.post("/v1/score", json=_payload(), headers=h)
    assert r.status_code == 200
    summary = client.get("/v1/metrics/summary", headers=h).json()
    assert summary["shadow"]["errors"] >= 1


# --- Promotion gate ---------------------------------------------------

def test_promotion_gate_pass_and_rollback(bundles, tmp_path):
    calibrate, policy_split = _frame(seed=3), _frame(seed=4)
    pointer = tmp_path / "serving.json"
    result = promote(
        bundles["challenger"], bundles["policy_path"], str(pointer),
        calibrate, policy_split, champion_dir=bundles["champion"],
    )
    assert result.passed, result.failures
    assert json.loads(pointer.read_text())["bundle_dir"] == bundles["challenger"]

    # Promote champion over it, then roll back to challenger.
    result2 = promote(
        bundles["champion"], bundles["policy_path"], str(pointer),
        calibrate, policy_split, champion_dir=bundles["challenger"],
    )
    assert result2.passed, result2.failures
    restored = rollback(str(pointer))
    assert restored["bundle_dir"] == bundles["challenger"]


def test_promotion_gate_rejects_tampered_bundle(bundles, tmp_path):
    import shutil

    tampered = tmp_path / "tampered"
    shutil.copytree(bundles["challenger"], tampered)
    model_file = next(tampered.glob("*.joblib"))
    model_file.write_bytes(model_file.read_bytes() + b"x")
    pointer = tmp_path / "serving.json"
    pointer.write_text(json.dumps({"bundle_dir": "keep-me"}))
    result = promote(
        str(tampered), bundles["policy_path"], str(pointer),
        _frame(seed=3), _frame(seed=4),
    )
    assert not result.passed
    assert json.loads(pointer.read_text())["bundle_dir"] == "keep-me"


def test_promotion_gate_rejects_cap_violation(bundles):
    policy = dict(bundles["policy"])
    policy["caps"] = {"review": 0.0, "block": 0.0}
    result = evaluate_gate(
        bundles["challenger"], policy, _frame(seed=3), _frame(seed=4)
    )
    assert not result.passed
    assert any("caps" in f for f in result.failures)


# --- Postgres parity (CI service container) ---------------------------

PG_URL = os.environ.get("FRAUDGUARD_TEST_DATABASE_URL")


@pytest.mark.skipif(not PG_URL, reason="no FRAUDGUARD_TEST_DATABASE_URL (CI provides it)")
def test_postgres_store_parity():
    from fraudguard.features.history import HistoryRecord, summarize_records
    from fraudguard.postgres_stores import PostgresApiStore, PostgresHistoryStore

    history = PostgresHistoryStore(PG_URL)
    api = PostgresApiStore(PG_URL)
    api.erase_card("ct_pg")
    records = [
        HistoryRecord(
            transaction_id=f"pg_{i}", card_token="ct_pg",
            timestamp=pd.Timestamp("2020-01-01", tz="UTC") + pd.Timedelta(days=i),
            amount=10.0 * (i + 1), merchant_id=f"m_{i % 2}",
            merchant_category="shopping_net", merch_lat=40.0, merch_long=-74.0,
        )
        for i in range(5)
    ]
    assert history.append_many(records) == 5
    assert history.append(records[0]) is False  # idempotent
    before = pd.Timestamp("2020-02-01", tz="UTC")
    prior = history.prior("ct_pg", before, window_days=60)
    assert len(prior) == 5
    summary = history.summary("ct_pg", before)
    expected = summarize_records(records)
    assert summary.history_depth == expected.history_depth
    assert summary.prior_amount_median == pytest.approx(
        expected.prior_amount_median
    )
    assert summary.seen_merchant_ids == expected.seen_merchant_ids

    api.put_decision_and_history(
        "pg_decision", "hash", {"decision": "APPROVE"}, "2020-02-01T00:00:00Z",
        ("pg_decision", "ct_pg", "2020-02-01T00:00:00+00:00", 50.0,
         "m_1", "shopping_net", 40.0, -74.0, "APPROVE"),
    )
    assert api.get_decision("pg_decision")[1]["decision"] == "APPROVE"
    counts = api.erase_card("ct_pg")
    assert counts["transaction_history"] == 6
    assert counts["decisions"] == 1
