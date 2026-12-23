"""Offline fs-1 feature build over the canonical frame.

Same definitions as `definitions.compute_features`, computed per card
with searchsorted window boundaries (velocity), cumulative sums
(amount deviation), a two-heap expanding median, and a two-pointer
sliding window (distinct counts). Parity with the online path is
tested, not assumed.

Prior semantics: strictly-before timestamp. For a row, `right` =
number of same-card rows with timestamp < t; every history feature
is a function of rows[:right] intersected with its window. Same-
timestamp rows share the same `right`, so they never see each other.
"""

from __future__ import annotations

import heapq
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from fraudguard.data.ingest import derive_channel
from fraudguard.data.splits import SplitManifest, dataset_hash
from fraudguard.features.definitions import (
    EARTH_RADIUS_KM,
    FEATURE_COLUMNS,
    FEATURE_SCHEMA_VERSION,
    GEO_VELOCITY_CAP_KMH,
    VELOCITY_WINDOWS,
)

_NS_PER_SECOND = 1_000_000_000


class FeatureBuildError(RuntimeError):
    pass


def _haversine_km_vec(
    lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray
) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlmb = np.radians(lon2 - lon1)
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.minimum(1.0, np.sqrt(a)))


def _expanding_medians(amounts: np.ndarray) -> np.ndarray:
    """out[k] = median(amounts[:k]) for k in 0..n (out[0] = NaN)."""
    n = len(amounts)
    out = np.full(n + 1, np.nan)
    low: list[float] = []  # max-heap via negation
    high: list[float] = []  # min-heap
    for k in range(n):
        x = float(amounts[k])
        if not low or x <= -low[0]:
            heapq.heappush(low, -x)
        else:
            heapq.heappush(high, x)
        if len(low) > len(high) + 1:
            heapq.heappush(high, -heapq.heappop(low))
        elif len(low) < len(high):
            heapq.heappush(low, -heapq.heappop(high))
        if len(low) > len(high):
            out[k + 1] = -low[0]
        else:
            out[k + 1] = (-low[0] + high[0]) / 2.0
    return out


def _distinct_in_windows(
    codes: np.ndarray, lefts: np.ndarray, rights: np.ndarray
) -> np.ndarray:
    """Distinct code count in codes[left:right] per row; left/right
    are non-decreasing, so a two-pointer Counter is O(n) amortized."""
    out = np.zeros(len(codes), dtype=np.int64)
    counter: Counter[int] = Counter()
    cur_l = cur_r = 0
    for i in range(len(codes)):
        left, right = int(lefts[i]), int(rights[i])
        while cur_r < right:
            counter[int(codes[cur_r])] += 1
            cur_r += 1
        while cur_l < left:
            code = int(codes[cur_l])
            counter[code] -= 1
            if counter[code] == 0:
                del counter[code]
            cur_l += 1
        out[i] = len(counter)
    return out


def _card_features(group: pd.DataFrame) -> dict[str, np.ndarray]:
    """History features for one card's rows, sorted by (timestamp, id)."""
    ts_ns = group["timestamp"].to_numpy(dtype="datetime64[ns]").astype(np.int64)
    amounts = group["amount"].to_numpy(dtype=float)
    n = len(group)
    right = np.searchsorted(ts_ns, ts_ns, side="left")  # prior count per row
    cum_amount = np.concatenate([[0.0], np.cumsum(amounts)])

    feats: dict[str, np.ndarray] = {}
    left_24h = right.copy()
    for label, window in VELOCITY_WINDOWS.items():
        window_ns = int(window.total_seconds()) * _NS_PER_SECOND
        left = np.searchsorted(ts_ns, ts_ns - window_ns, side="right")
        if label == "24h":
            left_24h = left
        feats[f"velocity_count_{label}"] = (right - left).astype(np.int64)
        feats[f"velocity_sum_{label}"] = cum_amount[right] - cum_amount[left]

    has_prior = right > 0
    prev_idx = np.maximum(right - 1, 0)

    minutes = np.full(n, np.nan)
    minutes[has_prior] = np.log1p(
        (ts_ns[has_prior] - ts_ns[prev_idx[has_prior]]) / (_NS_PER_SECOND * 60.0)
    )
    feats["minutes_since_prev_txn"] = minutes

    medians = _expanding_medians(amounts)
    prior_median = medians[right]
    ratio = np.full(n, np.nan)
    valid = has_prior & (prior_median > 0)
    ratio[valid] = amounts[valid] / prior_median[valid]
    feats["amount_ratio_to_prior_median"] = ratio

    logs = np.log(amounts)
    cum_log = np.concatenate([[0.0], np.cumsum(logs)])
    cum_log2 = np.concatenate([[0.0], np.cumsum(logs**2)])
    zscore = np.full(n, np.nan)
    enough = right >= 2
    if enough.any():
        mean = cum_log[right[enough]] / right[enough]
        var = np.maximum(cum_log2[right[enough]] / right[enough] - mean**2, 0.0)
        std = np.sqrt(var)
        ok = std > 0
        values = np.full(int(enough.sum()), np.nan)
        values[ok] = (logs[enough][ok] - mean[ok]) / std[ok]
        zscore[enough] = values
    feats["log_amount_zscore_prior"] = zscore

    for column, feature in (
        ("merchant_id", "merchant_novelty"),
        ("merchant_category", "category_novelty"),
    ):
        codes, _ = pd.factorize(group[column])
        first_ts = np.full(int(codes.max()) + 1 if n else 0, np.iinfo(np.int64).max)
        np.minimum.at(first_ts, codes, ts_ns)
        feats[feature] = (first_ts[codes] >= ts_ns).astype(np.int64)
        if column == "merchant_id":
            feats["distinct_merchants_24h"] = _distinct_in_windows(codes, left_24h, right)
        else:
            feats["distinct_categories_24h"] = _distinct_in_windows(codes, left_24h, right)

    merch_lat = group["merch_lat"].to_numpy(dtype=float)
    merch_long = group["merch_long"].to_numpy(dtype=float)
    geo_velocity = np.full(n, np.nan)
    if has_prior.any():
        hours = (ts_ns - ts_ns[prev_idx]) / (_NS_PER_SECOND * 3600.0)
        dist = _haversine_km_vec(
            merch_lat[prev_idx], merch_long[prev_idx], merch_lat, merch_long
        )
        ok = has_prior & (hours > 0) & np.isfinite(dist)
        geo_velocity[ok] = np.minimum(dist[ok] / hours[ok], GEO_VELOCITY_CAP_KMH)
    feats["geo_velocity_kmh"] = geo_velocity

    feats["history_depth"] = right.astype(np.int64)
    days = np.full(n, np.nan)
    days[has_prior] = (ts_ns[has_prior] - ts_ns[0]) / (_NS_PER_SECOND * 86400.0)
    feats["days_since_first_seen"] = days
    feats["is_first_transaction"] = (~has_prior).astype(np.int64)
    return feats


def build_features(
    df: pd.DataFrame, manifest: SplitManifest | None = None
) -> tuple[pd.DataFrame, dict[str, object]]:
    """Build fs-1 features for a canonical frame.

    Returns (features, report). Features are sorted by
    (timestamp, transaction_id) and carry transaction_id, is_fraud,
    and split when present in the input. When a manifest is given,
    the dataset hash must match it or the build refuses (spec:
    feature build is bound to the split manifest).
    """
    started = time.perf_counter()
    data_hash = dataset_hash(df)
    if manifest is not None and manifest.dataset_hash != data_hash:
        raise FeatureBuildError(
            "dataset hash does not match split manifest "
            f"({data_hash[:12]}… != {manifest.dataset_hash[:12]}…); "
            "refusing to build features against different data than the splits"
        )

    ordered = df.sort_values(
        ["card_token", "timestamp", "transaction_id"], kind="mergesort"
    ).reset_index(drop=True)

    history: dict[str, np.ndarray] = {}
    for _, group in ordered.groupby("card_token", sort=False):
        card_feats = _card_features(group)
        for name, values in card_feats.items():
            if name not in history:
                history[name] = np.empty(len(ordered), dtype=values.dtype)
            history[name][group.index.to_numpy()] = values

    ts = ordered["timestamp"]
    hour = ts.dt.hour + ts.dt.minute / 60.0
    geo_dist = _haversine_km_vec(
        ordered["card_lat"].to_numpy(dtype=float),
        ordered["card_long"].to_numpy(dtype=float),
        ordered["merch_lat"].to_numpy(dtype=float),
        ordered["merch_long"].to_numpy(dtype=float),
    )

    out = pd.DataFrame(
        {
            "transaction_id": ordered["transaction_id"].to_numpy(),
            "timestamp": ts.to_numpy(),
            "is_fraud": ordered["is_fraud"].to_numpy(),
            "log_amount": np.log1p(ordered["amount"].to_numpy(dtype=float)),
            "hour_sin": np.sin(2 * np.pi * hour / 24.0),
            "hour_cos": np.cos(2 * np.pi * hour / 24.0),
            "day_of_week": ts.dt.day_of_week.to_numpy(),
            "is_weekend": (ts.dt.day_of_week >= 5).astype(int).to_numpy(),
            "is_night": (ts.dt.hour < 6).astype(int).to_numpy(),
            "merchant_category": ordered["merchant_category"].to_numpy(),
            "channel": ordered["merchant_category"].map(derive_channel).to_numpy(),
            "log_geo_distance_km": np.log1p(geo_dist),
        }
    )
    for name, values in history.items():
        out[name] = values
    if "split" in ordered.columns:
        out["split"] = ordered["split"].to_numpy()

    out = out.sort_values(["timestamp", "transaction_id"], kind="mergesort").reset_index(
        drop=True
    )
    columns = ["transaction_id", "timestamp", "is_fraud"]
    if "split" in out.columns:
        columns.append("split")
    out = out[[*columns, *FEATURE_COLUMNS]]

    report: dict[str, object] = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "rows": int(len(out)),
        "dataset_hash": data_hash,
        "wall_seconds": round(time.perf_counter() - started, 2),
        "null_rates": {
            col: round(float(out[col].isna().mean()), 6) for col in FEATURE_COLUMNS
        },
    }
    return out, report


def write_features(
    df: pd.DataFrame, out_dir: str | Path, manifest: SplitManifest | None = None
) -> tuple[pd.DataFrame, dict[str, object]]:
    features, report = build_features(df, manifest=manifest)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    features.to_parquet(out_dir / "features.parquet", index=False)
    (out_dir / "feature_build_report.json").write_text(json.dumps(report, indent=2) + "\n")
    return features, report
