"""Online fs-1 path: request + history store -> feature vector.

The store supplies the last 30 days of prior rows (velocity/distinct
windows) and the all-history summary (novelty, deviation, depth);
`definitions.compute_features` does the rest. Append-after-decision
is the caller's contract — `record_from_request` builds the record
to append once a decision exists.
"""

from __future__ import annotations

import pandas as pd

from fraudguard.features.definitions import TransactionRequest, compute_features
from fraudguard.features.history import HistoryRecord, HistoryStore


def online_features(store: HistoryStore, request: TransactionRequest) -> dict[str, object]:
    prior = store.prior(request.card_token, request.timestamp, window_days=30)
    summary = store.summary(request.card_token, request.timestamp)
    return compute_features(request, prior, summary)


def record_from_request(
    request: TransactionRequest, decision: str | None = None
) -> HistoryRecord:
    return HistoryRecord(
        transaction_id=request.transaction_id,
        card_token=request.card_token,
        timestamp=request.timestamp,
        amount=request.amount,
        merchant_id=request.merchant_id,
        merchant_category=request.merchant_category,
        merch_lat=request.merch_lat,
        merch_long=request.merch_long,
        decision=decision,
    )


def request_from_row(row: pd.Series) -> TransactionRequest:
    """Canonical-frame row -> request (replay/simulator seeding)."""
    return TransactionRequest(
        transaction_id=str(row["transaction_id"]),
        card_token=str(row["card_token"]),
        timestamp=pd.Timestamp(row["timestamp"]),
        amount=float(row["amount"]),
        merchant_id=str(row["merchant_id"]),
        merchant_category=str(row["merchant_category"]),
        card_lat=float(row["card_lat"]),
        card_long=float(row["card_long"]),
        merch_lat=float(row["merch_lat"]),
        merch_long=float(row["merch_long"]),
    )


def record_from_row(row: pd.Series, decision: str | None = None) -> HistoryRecord:
    return record_from_request(request_from_row(row), decision=decision)
