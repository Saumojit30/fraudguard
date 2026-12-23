"""Leakage scaffolding (PRD §11): future rows must not change the past.

Feature-level future-invariance arrives in Change 2 where features
exist; this change proves it for ingestion values and frozen-manifest
split assignment.
"""

import pandas as pd

from fraudguard.data.ingest import DEV_SECRET, canonicalize
from fraudguard.data.splits import apply_split_manifest, assign_splits


def test_future_rows_do_not_change_ingested_values(raw_fixture):
    base = canonicalize(raw_fixture, DEV_SECRET)

    future = raw_fixture.copy()
    future["trans_date_trans_time"] = (
        pd.to_datetime(future["trans_date_trans_time"]) + pd.Timedelta(days=365)
    ).dt.strftime("%Y-%m-%d %H:%M:%S")
    future["trans_num"] = future["trans_num"] + "-future"
    grown = canonicalize(pd.concat([raw_fixture, future], ignore_index=True), DEV_SECRET)

    merged = base.merge(grown, on="transaction_id", suffixes=("", "_grown"))
    assert len(merged) == len(base)
    for col in ["card_token", "timestamp", "amount", "merchant_id", "channel", "is_fraud"]:
        assert (merged[col] == merged[f"{col}_grown"]).all(), col


def test_future_rows_do_not_change_frozen_split_assignment(canonical_fixture):
    split, manifest = assign_splits(canonical_fixture)

    future = canonical_fixture.copy()
    future["timestamp"] = future["timestamp"] + pd.Timedelta(days=365)
    future["transaction_id"] = future["transaction_id"] + "-future"
    grown = pd.concat([canonical_fixture, future], ignore_index=True)

    reapplied = apply_split_manifest(grown, manifest)
    original = reapplied[~reapplied["transaction_id"].str.endswith("-future")]
    merged = split[["transaction_id", "split"]].merge(
        original[["transaction_id", "split"]], on="transaction_id", suffixes=("", "_grown")
    )
    assert len(merged) == len(split)
    assert (merged["split"] == merged["split_grown"]).all()
    # And the future lands in test, as it should.
    future_rows = reapplied[reapplied["transaction_id"].str.endswith("-future")]
    assert (future_rows["split"] == "test").all()
