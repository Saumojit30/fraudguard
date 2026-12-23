import pandas as pd
import pytest

from fraudguard.data.splits import (
    DEFAULT_FRACTIONS,
    SPLIT_NAMES,
    apply_split_manifest,
    assign_splits,
    dataset_hash,
)


def test_split_fractions_and_strict_ordering(canonical_fixture):
    split, manifest = assign_splits(canonical_fixture)
    n = len(canonical_fixture)
    for name, frac in zip(SPLIT_NAMES, DEFAULT_FRACTIONS, strict=True):
        assert manifest.rows[name] == pytest.approx(frac * n, abs=2)
    max_ts = split.groupby("split")["timestamp"].max()
    min_ts = split.groupby("split")["timestamp"].min()
    for earlier, later in zip(SPLIT_NAMES[:-1], SPLIT_NAMES[1:], strict=True):
        assert max_ts[earlier] < min_ts[later]
    assert sum(manifest.rows.values()) == n
    assert sum(manifest.fraud.values()) == int(canonical_fixture["is_fraud"].sum())
    # Every split contains fraud in the fixture (stratified episodes).
    assert all(manifest.fraud[name] > 0 for name in SPLIT_NAMES)


def test_manifest_hash_matches_dataset(canonical_fixture):
    _, manifest = assign_splits(canonical_fixture)
    assert manifest.dataset_hash == dataset_hash(canonical_fixture)


def test_timestamp_ties_move_to_earlier_split(canonical_fixture):
    # Craft a frame where a large tie block straddles the train boundary.
    df = canonical_fixture.head(1000).copy().reset_index(drop=True)
    df["timestamp"] = pd.date_range("2020-01-01", periods=1000, freq="h", tz="UTC")
    df.loc[480:560, "timestamp"] = df.loc[480, "timestamp"]
    df = df.sort_values(["timestamp", "transaction_id"]).reset_index(drop=True)
    split, manifest = assign_splits(df)
    assert manifest.tie_adjustments > 0
    max_ts = split.groupby("split")["timestamp"].max()
    min_ts = split.groupby("split")["timestamp"].min()
    for earlier, later in zip(SPLIT_NAMES[:-1], SPLIT_NAMES[1:], strict=True):
        assert max_ts[earlier] < min_ts[later]


def test_invalid_fractions_rejected(canonical_fixture):
    with pytest.raises(ValueError, match="sum to 1.0"):
        assign_splits(canonical_fixture, fractions=(0.5, 0.15, 0.1, 0.1, 0.1))
    with pytest.raises(ValueError, match="positive"):
        assign_splits(canonical_fixture, fractions=(0.5, 0.15, 0.1, 0.25, 0.0))


def test_frozen_manifest_reproduces_assignment(canonical_fixture):
    split, manifest = assign_splits(canonical_fixture)
    reapplied = apply_split_manifest(canonical_fixture, manifest)
    merged = split[["transaction_id", "split"]].merge(
        reapplied[["transaction_id", "split"]], on="transaction_id", suffixes=("", "_again")
    )
    assert (merged["split"] == merged["split_again"]).all()
