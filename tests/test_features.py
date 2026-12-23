import math

import numpy as np
import pandas as pd
import pytest

from fraudguard.data.splits import SplitManifest, assign_splits
from fraudguard.features.offline import FeatureBuildError, build_features


def _crafted() -> pd.DataFrame:
    rows = [
        # card A: hand-computed sequence
        ("a0", "ct_a", "2020-01-01 10:00", 100.0, "m_1", "shopping_net"),
        ("a1", "ct_a", "2020-01-01 10:30", 50.0, "m_2", "grocery_pos"),
        ("a2", "ct_a", "2020-01-01 12:30", 200.0, "m_1", "shopping_net"),
        ("a3", "ct_a", "2020-01-02 10:00", 80.0, "m_3", "travel"),
        # card B: same-timestamp pair must not see each other
        ("b0", "ct_b", "2020-01-01 09:00", 20.0, "m_1", "shopping_net"),
        ("b1", "ct_b", "2020-01-01 09:00", 30.0, "m_2", "grocery_pos"),
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "transaction_id",
            "card_token",
            "timestamp",
            "amount",
            "merchant_id",
            "merchant_category",
        ],
    )
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df["channel"] = "unknown"
    df["card_lat"], df["card_long"] = 40.0, -74.0
    df["merch_lat"], df["merch_long"] = 40.1, -74.1
    df["is_fraud"] = 0
    return df


@pytest.fixture(scope="module")
def crafted_features() -> pd.DataFrame:
    feats, _ = build_features(_crafted())
    return feats.set_index("transaction_id")


def test_cold_start_values(crafted_features):
    a0 = crafted_features.loc["a0"]
    assert a0["velocity_count_1h"] == 0
    assert a0["velocity_sum_30d"] == 0.0
    assert a0["history_depth"] == 0
    assert a0["is_first_transaction"] == 1
    assert a0["merchant_novelty"] == 1
    assert a0["distinct_merchants_24h"] == 0
    for col in [
        "minutes_since_prev_txn",
        "amount_ratio_to_prior_median",
        "log_amount_zscore_prior",
        "geo_velocity_kmh",
        "days_since_first_seen",
    ]:
        assert math.isnan(a0[col]), col


def test_hand_computed_history_features(crafted_features):
    a2 = crafted_features.loc["a2"]
    assert a2["velocity_count_1h"] == 0  # prior at 10:00/10:30, window (11:30, 12:30)
    assert a2["velocity_count_24h"] == 2
    assert a2["velocity_sum_24h"] == 150.0
    assert a2["minutes_since_prev_txn"] == pytest.approx(math.log1p(120))
    assert a2["amount_ratio_to_prior_median"] == pytest.approx(200.0 / 75.0)
    mean_log = (math.log(100) + math.log(50)) / 2
    std_log = abs(math.log(100) - math.log(50)) / 2
    assert a2["log_amount_zscore_prior"] == pytest.approx(
        (math.log(200) - mean_log) / std_log
    )
    assert a2["merchant_novelty"] == 0
    assert a2["category_novelty"] == 0
    assert a2["distinct_merchants_24h"] == 2
    assert a2["distinct_categories_24h"] == 2
    assert a2["history_depth"] == 2
    assert a2["days_since_first_seen"] == pytest.approx(2.5 / 24)
    assert a2["is_first_transaction"] == 0
    assert a2["channel"] == "online"


def test_window_boundary_exclusive(crafted_features):
    a3 = crafted_features.loc["a3"]  # exactly 24h after a0
    assert a3["velocity_count_24h"] == 2  # a1, a2; a0 excluded
    assert a3["velocity_sum_24h"] == 250.0
    assert a3["velocity_count_7d"] == 3
    assert a3["merchant_novelty"] == 1
    assert a3["category_novelty"] == 1
    assert a3["channel"] == "unknown"  # travel has no suffix


def test_same_timestamp_rows_do_not_see_each_other(crafted_features):
    for txn in ("b0", "b1"):
        row = crafted_features.loc[txn]
        assert row["history_depth"] == 0
        assert row["velocity_count_30d"] == 0
        assert row["merchant_novelty"] == 1
        assert row["is_first_transaction"] == 1


def test_current_row_never_counts_itself(crafted_features):
    a1 = crafted_features.loc["a1"]
    assert a1["velocity_count_1h"] == 1  # only a0, not itself
    assert a1["velocity_sum_1h"] == 100.0
    assert a1["history_depth"] == 1


def test_dataset_hash_guard(canonical_fixture):
    _, manifest = assign_splits(canonical_fixture)
    build_features(canonical_fixture, manifest=manifest)  # matching: fine
    wrong = SplitManifest(
        fractions=manifest.fractions,
        cut_timestamps=manifest.cut_timestamps,
        rows=manifest.rows,
        fraud=manifest.fraud,
        tie_adjustments=0,
        dataset_hash="0" * 64,
        git_sha="test",
    )
    with pytest.raises(FeatureBuildError, match="does not match"):
        build_features(canonical_fixture, manifest=wrong)


def test_feature_report_null_rates(canonical_fixture):
    feats, report = build_features(canonical_fixture)
    assert report["rows"] == len(canonical_fixture)
    assert report["feature_schema_version"] == "fs-1"
    # Cold-start NaNs exist but are a minority.
    assert 0 < report["null_rates"]["minutes_since_prev_txn"] < 0.05
    assert report["null_rates"]["log_amount"] == 0.0
    assert not np.isnan(feats["velocity_count_24h"]).any()
