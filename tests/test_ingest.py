import json

import pandas as pd
import pytest

from fraudguard.data.ingest import (
    DEV_SECRET,
    SECRET_ENV_VAR,
    IngestionError,
    canonicalize,
    derive_channel,
    hash_card_token,
    ingest,
)
from fraudguard.data.schema import PII_COLUMNS


def test_canonicalize_drops_pii_and_hashes_cards(raw_fixture):
    out = canonicalize(raw_fixture, DEV_SECRET)
    for col in PII_COLUMNS:
        assert col not in out.columns
    assert "cc_num" not in out.columns
    assert out["card_token"].str.startswith("ct_").all()
    # One token per distinct raw card, stable across rows.
    assert out["card_token"].nunique() == raw_fixture["cc_num"].nunique()


def test_card_token_depends_on_secret():
    assert hash_card_token("4111111111111111", "secret-a") != hash_card_token(
        "4111111111111111", "secret-b"
    )
    assert hash_card_token("4111111111111111", "secret-a") == hash_card_token(
        "4111111111111111", "secret-a"
    )


def test_channel_derivation():
    assert derive_channel("shopping_net") == "online"
    assert derive_channel("grocery_pos") == "pos"
    assert derive_channel("mystery_category") == "unknown"


def test_unknown_channel_counted_not_dropped(raw_fixture):
    raw = raw_fixture.copy()
    # Baseline: suffix-less real categories already derive "unknown".
    baseline = int((canonicalize(raw, DEV_SECRET)["channel"] == "unknown").sum())
    # Pick 5 rows whose category currently derives a known channel.
    known = raw[raw["category"].str.endswith(("_net", "_pos"))].index[:5]
    raw.loc[known, "category"] = "mystery_category"
    out = canonicalize(raw, DEV_SECRET)
    assert int((out["channel"] == "unknown").sum()) == baseline + 5
    assert len(out) == len(raw)


def _write_raw_files(tmp_path, raw_fixture):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    half = len(raw_fixture) // 2
    raw_fixture.iloc[:half].to_csv(raw_dir / "fraudTrain.csv", index=False)
    raw_fixture.iloc[half:].to_csv(raw_dir / "fraudTest.csv", index=False)
    return raw_dir


def test_ingest_refuses_dev_secret(tmp_path, raw_fixture, monkeypatch):
    raw_dir = _write_raw_files(tmp_path, raw_fixture)
    with pytest.raises(IngestionError, match="development HMAC secret"):
        ingest(raw_dir, tmp_path / "out", secret=DEV_SECRET)


def test_ingest_refuses_missing_secret(tmp_path, raw_fixture, monkeypatch):
    monkeypatch.delenv(SECRET_ENV_VAR, raising=False)
    raw_dir = _write_raw_files(tmp_path, raw_fixture)
    with pytest.raises(IngestionError, match="no HMAC secret"):
        ingest(raw_dir, tmp_path / "out")


def test_ingest_end_to_end_and_idempotent(tmp_path, raw_fixture):
    raw_dir = _write_raw_files(tmp_path, raw_fixture)
    out_dir = tmp_path / "processed"
    report = ingest(raw_dir, out_dir, secret="test-secret-not-dev")

    assert report.rows_in == len(raw_fixture)
    assert report.rows_out == len(raw_fixture)
    assert report.fraud_count == int(raw_fixture["is_fraud"].sum())
    assert set(report.files) == {"fraudTrain.csv", "fraudTest.csv"}
    assert all(len(f["sha256"]) == 64 for f in report.files.values())
    assert sum(report.channel_counts.values()) == len(raw_fixture)

    parquet = pd.read_parquet(out_dir / "transactions.parquet")
    assert len(parquet) == len(raw_fixture)
    assert parquet["timestamp"].is_monotonic_increasing

    saved = json.loads((out_dir / "ingestion_report.json").read_text())
    assert saved["rows_out"] == report.rows_out

    # Idempotent: same inputs -> same report and same parquet bytes.
    first_bytes = (out_dir / "transactions.parquet").read_bytes()
    report2 = ingest(raw_dir, out_dir, secret="test-secret-not-dev")
    assert report2.to_dict() == report.to_dict()
    assert (out_dir / "transactions.parquet").read_bytes() == first_bytes
