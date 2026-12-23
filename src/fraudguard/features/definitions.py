"""Feature schema fs-1: one definition, two execution paths (PRD §6).

`compute_features` is the pure per-transaction definition used by the
online path; `offline.py` computes the same quantities vectorized for
training. The parity test (tests/test_feature_parity.py) is the
contract that they agree.

Semantics (design.md, no exceptions):
- Prior = same card, timestamp strictly before current.
- Windows are (t - window, t).
- Cold start: true-zero quantities are 0; undefined quantities
  (elapsed, deviation, geo-velocity) are NaN, flagged by
  `is_first_transaction` / `history_depth`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from fraudguard.data.ingest import derive_channel
from fraudguard.features.history import CardSummary, HistoryRecord, summarize_records

FEATURE_SCHEMA_VERSION = "fs-1"

VELOCITY_WINDOWS: dict[str, pd.Timedelta] = {
    "1h": pd.Timedelta(hours=1),
    "24h": pd.Timedelta(hours=24),
    "7d": pd.Timedelta(days=7),
    "30d": pd.Timedelta(days=30),
}

FEATURE_COLUMNS: list[str] = [
    # Transaction features
    "log_amount",
    "hour_sin",
    "hour_cos",
    "day_of_week",
    "is_weekend",
    "is_night",
    "merchant_category",
    "channel",
    "log_geo_distance_km",
    # History features
    "velocity_count_1h",
    "velocity_count_24h",
    "velocity_count_7d",
    "velocity_count_30d",
    "velocity_sum_1h",
    "velocity_sum_24h",
    "velocity_sum_7d",
    "velocity_sum_30d",
    "minutes_since_prev_txn",
    "amount_ratio_to_prior_median",
    "log_amount_zscore_prior",
    "merchant_novelty",
    "category_novelty",
    "distinct_merchants_24h",
    "distinct_categories_24h",
    "geo_velocity_kmh",
    "history_depth",
    "days_since_first_seen",
    "is_first_transaction",
]

CATEGORICAL_FEATURES = ["merchant_category", "channel"]
NUMERIC_FEATURES = [c for c in FEATURE_COLUMNS if c not in CATEGORICAL_FEATURES]

FEATURE_METADATA: dict[str, dict[str, str]] = {
    "log_amount": {"kind": "transaction", "definition": "log1p(amount)"},
    "hour_sin": {"kind": "transaction", "definition": "sin(2*pi*hour/24), UTC"},
    "hour_cos": {"kind": "transaction", "definition": "cos(2*pi*hour/24), UTC"},
    "day_of_week": {"kind": "transaction", "definition": "0=Mon..6=Sun, UTC"},
    "is_weekend": {"kind": "transaction", "definition": "Sat/Sun UTC"},
    "is_night": {"kind": "transaction", "definition": "hour < 6 UTC"},
    "merchant_category": {"kind": "transaction", "definition": "categorical passthrough"},
    "channel": {"kind": "transaction", "definition": "derived from category suffix"},
    "log_geo_distance_km": {
        "kind": "transaction",
        "definition": "log1p(haversine(card home, merchant)); NaN if coords missing",
    },
    "minutes_since_prev_txn": {
        "kind": "history",
        "definition": "log1p minutes since previous txn; NaN if none",
    },
    "amount_ratio_to_prior_median": {
        "kind": "history",
        "definition": "amount / median prior amount; NaN if no prior",
    },
    "log_amount_zscore_prior": {
        "kind": "history",
        "definition": "(log amount - prior mean log) / prior pop-std log; NaN if <2 prior",
    },
    "merchant_novelty": {"kind": "history", "definition": "1 if merchant never used by card"},
    "category_novelty": {"kind": "history", "definition": "1 if category never used by card"},
    "distinct_merchants_24h": {"kind": "history", "definition": "distinct merchants, prior 24h"},
    "distinct_categories_24h": {
        "kind": "history",
        "definition": "distinct categories, prior 24h",
    },
    "geo_velocity_kmh": {
        "kind": "history",
        "definition": "haversine(prev merchant, merchant)/hours, cap 2000; NaN if undefined",
    },
    "history_depth": {"kind": "history", "definition": "total prior transaction count"},
    "days_since_first_seen": {
        "kind": "history",
        "definition": "days since card first prior txn; NaN if none",
    },
    "is_first_transaction": {"kind": "history", "definition": "history_depth == 0"},
}
for _w in VELOCITY_WINDOWS:
    FEATURE_METADATA[f"velocity_count_{_w}"] = {
        "kind": "history",
        "definition": f"prior txn count in (t-{_w}, t)",
    }
    FEATURE_METADATA[f"velocity_sum_{_w}"] = {
        "kind": "history",
        "definition": f"prior amount sum in (t-{_w}, t)",
    }

GEO_VELOCITY_CAP_KMH = 2000.0
EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True)
class TransactionRequest:
    """Authorization-time facts only (PRD §6.1 trust boundary)."""

    transaction_id: str
    card_token: str
    timestamp: pd.Timestamp
    amount: float
    merchant_id: str
    merchant_category: str
    card_lat: float | None = None
    card_long: float | None = None
    merch_lat: float | None = None
    merch_long: float | None = None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def compute_features(
    request: TransactionRequest,
    prior_rows: list[HistoryRecord],
    summary: CardSummary | None = None,
) -> dict[str, object]:
    """Pure fs-1 feature computation for one transaction.

    `prior_rows` must cover at least the last 30 days (velocity and
    distinct windows); `summary` carries all-history aggregates. When
    `summary` is None it is derived from `prior_rows`, which then
    must be the card's full prior history.
    """
    t = pd.Timestamp(request.timestamp)
    # Defensive: enforce strictly-prior, same-card semantics here so
    # no caller can accidentally leak the current row into features.
    prior = sorted(
        (r for r in prior_rows if r.card_token == request.card_token and r.timestamp < t),
        key=lambda r: (r.timestamp, r.transaction_id),
    )
    if summary is None:
        summary = summarize_records(prior)

    hour = t.hour + t.minute / 60.0
    features: dict[str, object] = {
        "log_amount": math.log1p(request.amount),
        "hour_sin": math.sin(2 * math.pi * hour / 24.0),
        "hour_cos": math.cos(2 * math.pi * hour / 24.0),
        "day_of_week": t.weekday(),
        "is_weekend": int(t.weekday() >= 5),
        "is_night": int(t.hour < 6),
        "merchant_category": request.merchant_category,
        "channel": derive_channel(request.merchant_category),
        "log_geo_distance_km": (
            math.log1p(
                haversine_km(
                    request.card_lat, request.card_long, request.merch_lat, request.merch_long
                )
            )
            if None
            not in (request.card_lat, request.card_long, request.merch_lat, request.merch_long)
            else float("nan")
        ),
    }

    for label, window in VELOCITY_WINDOWS.items():
        in_window = [r for r in prior if r.timestamp > t - window]
        features[f"velocity_count_{label}"] = len(in_window)
        features[f"velocity_sum_{label}"] = float(sum(r.amount for r in in_window))

    last_24h = [r for r in prior if r.timestamp > t - VELOCITY_WINDOWS["24h"]]
    features["distinct_merchants_24h"] = len({r.merchant_id for r in last_24h})
    features["distinct_categories_24h"] = len({r.merchant_category for r in last_24h})

    if summary.prev_timestamp is not None:
        minutes = (t - summary.prev_timestamp).total_seconds() / 60.0
        features["minutes_since_prev_txn"] = math.log1p(max(minutes, 0.0))
    else:
        features["minutes_since_prev_txn"] = float("nan")

    if summary.prior_amount_median:
        features["amount_ratio_to_prior_median"] = (
            request.amount / summary.prior_amount_median
        )
    else:
        features["amount_ratio_to_prior_median"] = float("nan")

    if (
        summary.history_depth >= 2
        and summary.prior_log_mean is not None
        and summary.prior_log_std
    ):
        features["log_amount_zscore_prior"] = (
            math.log(request.amount) - summary.prior_log_mean
        ) / summary.prior_log_std
    else:
        features["log_amount_zscore_prior"] = float("nan")

    features["merchant_novelty"] = int(request.merchant_id not in summary.seen_merchant_ids)
    features["category_novelty"] = int(request.merchant_category not in summary.seen_categories)

    geo_velocity = float("nan")
    if (
        summary.prev_timestamp is not None
        and summary.prev_merch_lat is not None
        and summary.prev_merch_long is not None
        and request.merch_lat is not None
        and request.merch_long is not None
    ):
        hours = (t - summary.prev_timestamp).total_seconds() / 3600.0
        if hours > 0:
            dist = haversine_km(
                summary.prev_merch_lat,
                summary.prev_merch_long,
                request.merch_lat,
                request.merch_long,
            )
            geo_velocity = min(dist / hours, GEO_VELOCITY_CAP_KMH)
    features["geo_velocity_kmh"] = geo_velocity

    features["history_depth"] = int(summary.history_depth)
    features["days_since_first_seen"] = (
        (t - summary.first_seen).total_seconds() / 86400.0
        if summary.first_seen is not None
        else float("nan")
    )
    features["is_first_transaction"] = int(summary.history_depth == 0)

    return {col: features[col] for col in FEATURE_COLUMNS}
