"""Canonical schema and validation for FraudGuard transaction data.

Two shapes exist (see openspec change data-ingestion-and-splits/design.md):

- **Raw**: Sparkov CSV columns as downloaded.
- **Canonical**: post-ingestion table — PII dropped, card identity
  HMAC-hashed to ``card_token``, channel derived, UTC timestamps.

Validation collects *all* violations into one :class:`SchemaError`
instead of failing on the first: a data file that fails one check
usually fails several, and the operator should see them in one run.
"""

from __future__ import annotations

import pandas as pd
from pandas.api import types as pdt

RAW_COLUMNS: tuple[str, ...] = (
    "trans_date_trans_time",
    "cc_num",
    "merchant",
    "category",
    "amt",
    "first",
    "last",
    "gender",
    "street",
    "city",
    "state",
    "zip",
    "lat",
    "long",
    "city_pop",
    "job",
    "dob",
    "trans_num",
    "unix_time",
    "merch_lat",
    "merch_long",
    "is_fraud",
)

#: Columns dropped at ingestion and never persisted (PII / protected proxies).
PII_COLUMNS: tuple[str, ...] = (
    "first",
    "last",
    "street",
    "dob",
    "gender",
    "job",
    "city",
    "state",
    "zip",
    "city_pop",
)

CANONICAL_COLUMNS: tuple[str, ...] = (
    "transaction_id",
    "card_token",
    "timestamp",
    "amount",
    "merchant_id",
    "merchant_category",
    "channel",
    "card_lat",
    "card_long",
    "merch_lat",
    "merch_long",
    "is_fraud",
)

CHANNELS: frozenset[str] = frozenset({"online", "pos", "unknown"})


class SchemaError(ValueError):
    """Raised when a frame violates the raw or canonical schema."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__(
            f"schema validation failed with {len(violations)} violation(s):\n"
            + "\n".join(f"  - {v}" for v in violations)
        )


def _check_amount(series: pd.Series, name: str, violations: list[str]) -> None:
    if not pdt.is_numeric_dtype(series):
        violations.append(f"{name}: expected numeric dtype, got {series.dtype}")
        return
    if series.isna().any():
        violations.append(f"{name}: {int(series.isna().sum())} null value(s)")
    non_positive = int((series.dropna() <= 0).sum())
    if non_positive:
        violations.append(f"{name}: {non_positive} non-positive value(s), amounts must be > 0")


def _check_label(series: pd.Series, name: str, violations: list[str]) -> None:
    values = set(series.dropna().unique().tolist())
    if not values <= {0, 1}:
        violations.append(f"{name}: values must be in {{0, 1}}, found {sorted(map(str, values))}")
    if series.isna().any():
        violations.append(f"{name}: {int(series.isna().sum())} null value(s)")


def _check_coords(df: pd.DataFrame, lat: str, long: str, violations: list[str]) -> None:
    for col, lo, hi in ((lat, -90.0, 90.0), (long, -180.0, 180.0)):
        series = df[col]
        if not pdt.is_numeric_dtype(series):
            violations.append(f"{col}: expected numeric dtype, got {series.dtype}")
            continue
        out = int(((series < lo) | (series > hi)).sum())
        if out:
            violations.append(f"{col}: {out} value(s) outside [{lo}, {hi}]")


def _check_unique_id(series: pd.Series, name: str, violations: list[str]) -> None:
    if series.isna().any():
        violations.append(f"{name}: {int(series.isna().sum())} null value(s)")
    dupes = int(series.duplicated().sum())
    if dupes:
        violations.append(f"{name}: {dupes} duplicate value(s), must be unique")


def validate_raw(df: pd.DataFrame) -> None:
    """Validate a raw Sparkov-shaped frame. Raises SchemaError listing all violations."""
    violations: list[str] = []
    missing = [c for c in RAW_COLUMNS if c not in df.columns]
    if missing:
        violations.append(f"missing required column(s): {missing}")
        # Without the columns, deeper checks would only add noise.
        raise SchemaError(violations)

    _check_amount(df["amt"], "amt", violations)
    _check_label(df["is_fraud"], "is_fraud", violations)
    _check_unique_id(df["trans_num"], "trans_num", violations)
    _check_coords(df, "lat", "long", violations)
    _check_coords(df, "merch_lat", "merch_long", violations)

    if df["cc_num"].isna().any():
        violations.append(f"cc_num: {int(df['cc_num'].isna().sum())} null value(s)")

    parsed = pd.to_datetime(df["trans_date_trans_time"], errors="coerce")
    unparseable = int(parsed.isna().sum() - df["trans_date_trans_time"].isna().sum())
    if unparseable > 0:
        violations.append(f"trans_date_trans_time: {unparseable} unparseable timestamp(s)")
    if df["trans_date_trans_time"].isna().any():
        violations.append(
            f"trans_date_trans_time: {int(df['trans_date_trans_time'].isna().sum())} null value(s)"
        )

    if violations:
        raise SchemaError(violations)


def validate_canonical(df: pd.DataFrame) -> None:
    """Validate a canonical post-ingestion frame. Raises SchemaError listing all violations."""
    violations: list[str] = []

    missing = [c for c in CANONICAL_COLUMNS if c not in df.columns]
    extra = [c for c in df.columns if c not in CANONICAL_COLUMNS]
    if missing:
        violations.append(f"missing canonical column(s): {missing}")
    if extra:
        violations.append(f"unexpected column(s) in canonical frame: {extra}")
    leaked_pii = [c for c in PII_COLUMNS if c in df.columns]
    if leaked_pii:
        violations.append(f"PII column(s) present in canonical frame: {leaked_pii}")
    if missing:
        raise SchemaError(violations)

    _check_amount(df["amount"], "amount", violations)
    _check_label(df["is_fraud"], "is_fraud", violations)
    _check_unique_id(df["transaction_id"], "transaction_id", violations)
    _check_coords(df, "card_lat", "card_long", violations)
    _check_coords(df, "merch_lat", "merch_long", violations)

    if not pdt.is_datetime64_any_dtype(df["timestamp"]):
        violations.append(f"timestamp: expected datetime dtype, got {df['timestamp'].dtype}")
    elif getattr(df["timestamp"].dtype, "tz", None) is None:
        violations.append("timestamp: must be timezone-aware (UTC)")
    if df["timestamp"].isna().any():
        violations.append(f"timestamp: {int(df['timestamp'].isna().sum())} null value(s)")

    bad_channels = sorted(set(df["channel"].dropna().unique()) - CHANNELS)
    if bad_channels:
        violations.append(f"channel: values must be in {sorted(CHANNELS)}, found {bad_channels}")

    tokens = df["card_token"].dropna().astype(str)
    bad_tokens = int((~tokens.str.startswith("ct_")).sum())
    if bad_tokens:
        violations.append(f"card_token: {bad_tokens} value(s) without 'ct_' prefix (raw PAN?)")
    if df["card_token"].isna().any():
        violations.append(f"card_token: {int(df['card_token'].isna().sum())} null value(s)")

    if violations:
        raise SchemaError(violations)
