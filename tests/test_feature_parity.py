"""Offline/online parity + feature future-invariance (PRD §6.3, §11)."""

import math

import pandas as pd

from fraudguard.data.synthetic import make_fixture
from fraudguard.features.definitions import FEATURE_COLUMNS
from fraudguard.features.history import SqliteHistoryStore
from fraudguard.features.offline import build_features
from fraudguard.features.online import online_features, record_from_row, request_from_row


def _assert_close(online: dict, offline_row: pd.Series) -> None:
    for col in FEATURE_COLUMNS:
        value, expected = online[col], offline_row[col]
        if isinstance(value, str):
            assert value == expected, col
        elif isinstance(value, float) and math.isnan(value):
            assert math.isnan(float(expected)), col
        else:
            assert math.isclose(
                float(value), float(expected), rel_tol=1e-9, abs_tol=1e-9
            ), f"{col}: online={value} offline={expected}"


def test_offline_online_parity_full_replay():
    df = make_fixture(seed=123, n_cards=10, n_merchants=16, n_days=60)
    feats, _ = build_features(df)
    offline = feats.set_index("transaction_id")

    store = SqliteHistoryStore()
    ordered = df.sort_values(["timestamp", "transaction_id"], kind="mergesort")
    for _, row in ordered.iterrows():
        online = online_features(store, request_from_row(row))
        _assert_close(online, offline.loc[row["transaction_id"]])
        assert store.append(record_from_row(row)) is True


def test_future_rows_and_labels_do_not_change_past_features(canonical_fixture):
    base, _ = build_features(canonical_fixture)

    future = canonical_fixture.copy()
    future["timestamp"] = future["timestamp"] + pd.Timedelta(days=365)
    future["transaction_id"] = future["transaction_id"] + "-future"
    future["is_fraud"] = 1 - future["is_fraud"]  # shuffled future labels
    grown, _ = build_features(
        pd.concat([canonical_fixture, future], ignore_index=True)
    )

    original = grown[~grown["transaction_id"].str.endswith("-future")].reset_index(drop=True)
    pd.testing.assert_frame_equal(
        base.reset_index(drop=True), original, check_exact=True
    )
