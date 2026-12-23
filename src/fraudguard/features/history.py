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
import threading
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
CREATE INDEX IF NOT EXISTS idx_history_card_cover
    ON transaction_history
    (card_token, timestamp, amount, merchant_id, merchant_category,
     merch_lat, merch_long);
"""


def _iso(ts: pd.Timestamp) -> str:
    return pd.Timestamp(ts).tz_convert("UTC").isoformat()


class SqliteHistoryStore:
    """SQLite-backed HistoryStore. Timestamps stored as UTC ISO strings
    (lexicographic order = chronological order for a fixed format)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        self._lock = threading.Lock()  # writes only; reads are per-thread
        self._local = threading.local()
        # Shared in-memory DBs cannot use per-thread connections.
        self._shared = self._new_conn() if self._path == ":memory:" else None
        conn = self._conn
        conn.executescript(_SCHEMA)
        conn.commit()

    def _new_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, check_same_thread=False, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-64000")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @property
    def _conn(self) -> sqlite3.Connection:
        if self._shared is not None:
            return self._shared
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._new_conn()
            self._local.conn = conn
        return conn

    def append(self, record: HistoryRecord) -> bool:
        with self._lock:
            return self._append_locked(record)

    def _append_locked(self, record: HistoryRecord) -> bool:
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO transaction_history VALUES (?,?,?,?,?,?,?,?,?)",
            self._row(record),
        )
        self._conn.commit()
        return cur.rowcount == 1

    def append_many(self, records: list[HistoryRecord]) -> int:
        with self._lock:
            return self._append_many_locked(records)

    def _append_many_locked(self, records: list[HistoryRecord]) -> int:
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
        """SQL-aggregate summary instead of loading all prior rows.

        Equivalent to summarize_records over strictly-prior rows
        (parity-tested); loading a card's full history per request
        measured seconds on a cold 435MB store.
        """
        bound = _iso(before)
        if True:
            agg = self._conn.execute(
                """SELECT COUNT(*), MIN(timestamp), AVG(LN(amount)),
                          AVG(LN(amount) * LN(amount))
                   FROM transaction_history
                   WHERE card_token=? AND timestamp<?""",
                (card_token, bound),
            ).fetchone()
            n = int(agg[0])
            if n == 0:
                return CardSummary()
            prev = self._conn.execute(
                """SELECT timestamp, merch_lat, merch_long
                   FROM transaction_history
                   WHERE card_token=? AND timestamp<?
                   ORDER BY timestamp DESC, transaction_id DESC LIMIT 1""",
                (card_token, bound),
            ).fetchone()
            median_rows = self._conn.execute(
                """SELECT amount FROM transaction_history
                   WHERE card_token=? AND timestamp<?
                   ORDER BY amount LIMIT 2 OFFSET ?""",
                (card_token, bound, (n - 1) // 2),
            ).fetchall()
            merchants = self._conn.execute(
                """SELECT DISTINCT merchant_id FROM transaction_history
                   WHERE card_token=? AND timestamp<?""",
                (card_token, bound),
            ).fetchall()
            categories = self._conn.execute(
                """SELECT DISTINCT merchant_category FROM transaction_history
                   WHERE card_token=? AND timestamp<?""",
                (card_token, bound),
            ).fetchall()
        amounts = [float(r[0]) for r in median_rows]
        median = amounts[0] if n % 2 == 1 else (amounts[0] + amounts[1]) / 2
        log_mean = float(agg[2])
        log_var = max(float(agg[3]) - log_mean**2, 0.0)
        return CardSummary(
            history_depth=n,
            first_seen=pd.Timestamp(str(agg[1])),
            prev_timestamp=pd.Timestamp(str(prev[0])),
            prev_merch_lat=None if prev[1] is None else float(prev[1]),
            prev_merch_long=None if prev[2] is None else float(prev[2]),
            prior_amount_median=median,
            prior_log_mean=log_mean,
            prior_log_std=math.sqrt(log_var),
            seen_merchant_ids=frozenset(str(r[0]) for r in merchants),
            seen_categories=frozenset(str(r[0]) for r in categories),
        )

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
