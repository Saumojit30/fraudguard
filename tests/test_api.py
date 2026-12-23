import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from fraudguard.api.app import ApiConfig, create_app
from fraudguard.features.definitions import FEATURE_COLUMNS
from fraudguard.models.artifacts import save_bundle
from fraudguard.models.calibration import PlattCalibrator
from fraudguard.models.candidates import train_lightgbm
from fraudguard.policy.costs import CostParams

API_KEY = "test-key"


def _feature_frame(n=2000, seed=42):
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.1).astype(int)
    df = pd.DataFrame({c: rng.normal(size=n) for c in FEATURE_COLUMNS})
    df["merchant_category"] = rng.choice(["shopping_net", "grocery_pos"], size=n)
    df["channel"] = rng.choice(["online", "pos"], size=n)
    df["log_amount"] = 3 + y * 3 + rng.normal(size=n) * 0.5
    df["is_fraud"] = y
    return df


@pytest.fixture(scope="module")
def bundle_and_policy(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("api")
    train, tune = _feature_frame(seed=1), _feature_frame(seed=2)
    model, _, _ = train_lightgbm(train, tune, {"learning_rate": 0.1, "num_leaves": 15})
    calibrator = PlattCalibrator().fit(model.predict_score(tune), tune["is_fraud"].to_numpy())
    bundle = save_bundle(tmp / "bundle", model, calibrator, {"run_id": "fixture-1"})
    policy = {
        "policy_version": "pol-test",
        "cost_params": CostParams().to_dict(),
        "multipliers": {"review": 1.0, "block": 1.0},
    }
    policy_path = tmp / "policy.json"
    policy_path.write_text(json.dumps(policy))
    return str(bundle), str(policy_path)


def make_client(bundle_and_policy, tmp_path, **overrides):
    bundle, policy = bundle_and_policy
    config = ApiConfig(
        api_key=API_KEY, bundle_dir=bundle, policy_path=policy,
        db_path=str(tmp_path / "test.db"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        **overrides,
    )
    app = create_app(config, **{k: v for k, v in overrides.items()
                                if k in ("history_store", "audit_sink")})
    return TestClient(app), app


def payload(**overrides):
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


def test_happy_path_and_idempotent_replay(bundle_and_policy, tmp_path):
    client, app = make_client(bundle_and_policy, tmp_path)
    r = client.post("/v1/score", json=payload(), headers={"X-API-Key": API_KEY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["decision"] in ("APPROVE", "REVIEW", "BLOCK")
    assert body["model_version"] == "fixture-1"
    assert body["policy_version"] == "pol-test"
    assert body["feature_schema_version"] == "fs-1"
    assert 0 <= body["fraud_probability"] <= 1

    replay = client.post("/v1/score", json=payload(), headers={"X-API-Key": API_KEY})
    assert replay.json() == body
    # history appended exactly once
    prior = app.state.history.prior(
        "ct_test", pd.Timestamp("2021-01-01", tz="UTC"), window_days=3650
    )
    assert len(prior) == 1

    conflict = client.post(
        "/v1/score", json=payload(amount=999.0), headers={"X-API-Key": API_KEY}
    )
    assert conflict.status_code == 409


def test_auth_and_validation(bundle_and_policy, tmp_path):
    client, _ = make_client(bundle_and_policy, tmp_path)
    assert client.post("/v1/score", json=payload()).status_code == 401
    assert client.get("/v1/metrics/summary").status_code == 401
    h = {"X-API-Key": API_KEY}
    # client-supplied feature: trust boundary
    assert client.post("/v1/score", json=payload(velocity_count_1h=0), headers=h).status_code == 422
    assert client.post("/v1/score", json=payload(amount=-5), headers=h).status_code == 422
    assert client.post(
        "/v1/score", json=payload(timestamp="2999-01-01T00:00:00Z"), headers=h
    ).status_code == 422
    assert client.post("/v1/score", json=payload(currency="EUR"), headers=h).status_code == 422
    # unknown category + missing coords still score
    r = client.post(
        "/v1/score",
        json=payload(transaction_id="txn_new", merchant_category="crypto_atm",
                     merchant_lat=None, merchant_long=None),
        headers=h,
    )
    assert r.status_code == 200, r.text


def test_rate_limit(bundle_and_policy, tmp_path):
    client, _ = make_client(bundle_and_policy, tmp_path, rate_limit_rps=2)
    h = {"X-API-Key": API_KEY}
    codes = [
        client.post("/v1/score", json=payload(transaction_id=f"t{i}"), headers=h).status_code
        for i in range(5)
    ]
    assert 429 in codes


class BrokenHistory:
    def prior(self, *a, **k):
        raise RuntimeError("history down")

    def summary(self, *a, **k):
        raise RuntimeError("history down")

    def append(self, record):
        raise RuntimeError("history down")


def test_degraded_history_floor(bundle_and_policy, tmp_path):
    bundle, policy = bundle_and_policy
    config = ApiConfig(
        api_key=API_KEY, bundle_dir=bundle, policy_path=policy,
        db_path=str(tmp_path / "deg.db"), outbox_path=str(tmp_path / "o.jsonl"),
    )
    client = TestClient(create_app(config, history_store=BrokenHistory()))
    h = {"X-API-Key": API_KEY}
    r = client.post("/v1/score", json=payload(amount=500.0), headers=h)
    assert r.status_code == 200
    assert r.json()["degraded"] is True
    assert r.json()["decision"] in ("REVIEW", "BLOCK")


class BrokenSink:
    def write(self, event):
        raise RuntimeError("audit down")


def test_audit_outage_spills_to_outbox(bundle_and_policy, tmp_path):
    bundle, policy = bundle_and_policy
    config = ApiConfig(
        api_key=API_KEY, bundle_dir=bundle, policy_path=policy,
        db_path=str(tmp_path / "aud.db"), outbox_path=str(tmp_path / "outbox.jsonl"),
    )
    app = create_app(config, audit_sink=BrokenSink())
    client = TestClient(app)
    r = client.post("/v1/score", json=payload(), headers={"X-API-Key": API_KEY})
    assert r.status_code == 200
    app.state.audit.flush()
    assert app.state.audit.spilled == 1
    assert (tmp_path / "outbox.jsonl").exists()


def test_corrupt_bundle_readiness(bundle_and_policy, tmp_path):
    bundle, policy = bundle_and_policy
    config = ApiConfig(
        api_key=API_KEY, bundle_dir=str(tmp_path / "nope"), policy_path=policy,
        db_path=str(tmp_path / "c.db"), outbox_path=str(tmp_path / "o.jsonl"),
    )
    client = TestClient(create_app(config))
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 503
    r = client.post("/v1/score", json=payload(), headers={"X-API-Key": API_KEY})
    assert r.status_code == 503


def test_health_and_metrics(bundle_and_policy, tmp_path):
    client, _ = make_client(bundle_and_policy, tmp_path)
    assert client.get("/health/live").json() == {"status": "live"}
    assert client.get("/health/ready").status_code == 200
    client.post("/v1/score", json=payload(), headers={"X-API-Key": API_KEY})
    m = client.get("/v1/metrics/summary", headers={"X-API-Key": API_KEY}).json()
    assert m["scored"] == 1
    assert m["latency_ms"]["p50"] > 0
