"""Transaction history store: the online path's memory (PRD §6.4).

Interface first, SQLite implementation now (stdlib only), Postgres
later behind the same contract (Changes 5/7). Semantics that matter:

- Append happens **after** the decision for a transaction, so a
  transaction never sees itself in history.
- Append is idempotent by ``transaction_id``: retries never
  double-count velocity.
- Every query is strictly-prior: ``timestamp < before``. Same-
  timestamp transactions do not see each other (design.md).
- ``summary`` aggregates over **all** prior history, not just the
  recent window, because novelty and amount deviation are
  all-history quantities.
"""

from __future__ import annotations

import math
import sqlite3
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pandas as pd


@dataclass(frozen=True)
class HistoryRecord:
    transaction_id: str
    card_token: str
    timestamp: pd.Timestamp
    amount: float
    merchant_id: str
    merchant_category: str
    merch_lat: float | None = None
    merch_long: float | None = None
    decision: str | None = None


@dataclass(frozen=True)
class CardSummary:
    """All-history aggregates over strictly-prior rows for one card."""

    history_depth: int = 0
    first_seen: pd.Timestamp | None = None
    prev_timestamp: pd.Timestamp | None = None
    prev_merch_lat: float | None = None
    prev_merch_long: float | None = None
    prior_amount_median: float | None = None
    prior_log_mean: float | None = None
    prior_log_std: float | None = None  # population std (ddof=0), both paths
    seen_merchant_ids: frozenset[str] = frozenset()
    seen_categories: frozenset[str] = frozenset()


def summarize_records(records: list[HistoryRecord]) -> CardSummary:
    """Build a CardSummary from prior records (assumed strictly prior)."""
    if not records:
        return CardSummary()
    ordered = sorted(records, key=lambda r: (r.timestamp, r.transaction_id))
    amounts = [r.amount for r in ordered]
    logs = [math.log(a) for a in amounts]
    mean = statistics.fmean(logs)
    std = math.sqrt(statistics.fmean([(x - mean) ** 2 for x in logs]))
    prev = ordered[-1]
    return CardSummary(
        history_depth=len(ordered),
        first_seen=ordered[0].timestamp,
        prev_timestamp=prev.timestamp,
        prev_merch_lat=prev.merch_lat,
        prev_merch_long=prev.merch_long,
        prior_amount_median=float(statistics.median(amounts)),
        prior_log_mean=mean,
        prior_log_std=std,
        seen_merchant_ids=frozenset(r.merchant_id for r in ordered),
        seen_categories=frozenset(r.merchant_category for r in ordered),
    )


class HistoryStore(Protocol):
    def append(self, record: HistoryRecord) -> bool:
        """Append after decision. False if transaction_id already stored."""
        ...

    def append_many(self, records: list[HistoryRecord]) -> int:
        """Bulk append (seeding/simulator). Returns rows inserted."""
        ...

    def prior(
        self, card_token: str, before: pd.Timestamp, window_days: int = 30
    ) -> list[HistoryRecord]:
        """Prior records in (before - window_days, before), oldest first."""
        ...

    def summary(self, card_token: str, before: pd.Timestamp) -> CardSummary:
        """All-history aggregates over records strictly before `before`."""
        ...


_SCHEMA = """
CREATE TABLE IF NOT EXISTS transaction_history (
    transaction_id TEXT PRIMARY KEY,
    card_token TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    amount REAL NOT NULL,
    merchant_id TEXT NOT NULL,
    merchant_category TEXT NOT NULL,
    merch_lat REAL,
    merch_long REAL,
    decision TEXT
);
CREATE INDEX IF NOT EXISTS idx_history_card_ts
    ON transaction_history (card_token, timestamp);
"""


def _iso(ts: pd.Timestamp) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").isoformat()


class SqliteHistoryStore:
    """SQLite-backed HistoryStore. Timestamps stored as UTC ISO strings
    (lexicographic order = chronological order for a fixed format)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path))
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def append(self, record: HistoryRecord) -> bool:
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO transaction_history VALUES (?,?,?,?,?,?,?,?,?)",
            self._row(record),
        )
        self._conn.commit()
        return cur.rowcount == 1

    def append_many(self, records: list[HistoryRecord]) -> int:
        cur = self._conn.executemany(
            "INSERT OR IGNORE INTO transaction_history VALUES (?,?,?,?,?,?,?,?,?)",
            [self._row(r) for r in records],
        )
        self._conn.commit()
        return cur.rowcount

    @staticmethod
    def _row(r: HistoryRecord) -> tuple[object, ...]:
        return (
            r.transaction_id,
            r.card_token,
            _iso(r.timestamp),
            float(r.amount),
            r.merchant_id,
            r.merchant_category,
            r.merch_lat,
            r.merch_long,
            r.decision,
        )

    def prior(
        self, card_token: str, before: pd.Timestamp, window_days: int = 30
    ) -> list[HistoryRecord]:
        start = pd.Timestamp(before) - pd.Timedelta(days=window_days)
        rows = self._conn.execute(
            """SELECT transaction_id, card_token, timestamp, amount,
                      merchant_id, merchant_category, merch_lat, merch_long, decision
               FROM transaction_history
               WHERE card_token = ? AND timestamp > ? AND timestamp < ?
               ORDER BY timestamp, transaction_id""",
            (card_token, _iso(start), _iso(before)),
        ).fetchall()
        return [self._record(row) for row in rows]

    def summary(self, card_token: str, before: pd.Timestamp) -> CardSummary:
        rows = self._conn.execute(
            """SELECT transaction_id, card_token, timestamp, amount,
                      merchant_id, merchant_category, merch_lat, merch_long, decision
               FROM transaction_history
               WHERE card_token = ? AND timestamp < ?
               ORDER BY timestamp, transaction_id""",
            (card_token, _iso(before)),
        ).fetchall()
        return summarize_records([self._record(row) for row in rows])

    @staticmethod
    def _record(row: tuple[object, ...]) -> HistoryRecord:
        return HistoryRecord(
            transaction_id=str(row[0]),
            card_token=str(row[1]),
            timestamp=pd.Timestamp(str(row[2])),
            amount=float(row[3]),  # type: ignore[arg-type]
            merchant_id=str(row[4]),
            merchant_category=str(row[5]),
            merch_lat=None if row[6] is None else float(row[6]),  # type: ignore[arg-type]
            merch_long=None if row[7] is None else float(row[7]),  # type: ignore[arg-type]
            decision=None if row[8] is None else str(row[8]),
        )

    def close(self) -> None:
        self._conn.close()
