import hashlib

import pandas as pd

from fraudguard.data.schema import validate_canonical, validate_raw
from fraudguard.data.synthetic import make_fixture


def _frame_hash(df: pd.DataFrame) -> str:
    return hashlib.sha256(
        pd.util.hash_pandas_object(df, index=True).to_numpy().tobytes()
    ).hexdigest()


def test_fixture_deterministic_per_seed():
    a = make_fixture(seed=42, n_cards=10, n_merchants=16, n_days=60)
    b = make_fixture(seed=42, n_cards=10, n_merchants=16, n_days=60)
    assert _frame_hash(a) == _frame_hash(b)


def test_fixture_differs_across_seeds_same_schema():
    a = make_fixture(seed=42, n_cards=10, n_merchants=16, n_days=60)
    b = make_fixture(seed=7, n_cards=10, n_merchants=16, n_days=60)
    assert list(a.columns) == list(b.columns)
    assert _frame_hash(a) != _frame_hash(b)


def test_fixture_prevalence_near_target(canonical_fixture):
    rate = float(canonical_fixture["is_fraud"].mean())
    assert 0.002 <= rate <= 0.010


def test_fixture_schemas_valid(canonical_fixture, raw_fixture):
    validate_canonical(canonical_fixture)
    validate_raw(raw_fixture)
    assert len(canonical_fixture) == len(raw_fixture)


def test_fixture_fraud_has_planted_signals(canonical_fixture):
    fraud = canonical_fixture[canonical_fixture["is_fraud"] == 1]
    legit = canonical_fixture[canonical_fixture["is_fraud"] == 0]
    # Planted: fraud amounts far above legit, mostly online, mostly night.
    assert fraud["amount"].median() > 3 * legit["amount"].median()
    assert (fraud["channel"] == "online").mean() > 0.8
    assert (fraud["timestamp"].dt.hour < 6).mean() > 0.7
