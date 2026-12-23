"""Postgres implementations of the history/API stores (Change 7).

Selected when FRAUDGUARD_DATABASE_URL is set; SQLite stays the
default. Same schema and semantics as the SQLite stores:
strictly-prior queries, idempotent append by transaction_id,
SQL-aggregate card summary. Median uses percentile_cont
(linear interpolation) vs SQLite's offset median — identical
for odd counts, within interpolation tolerance otherwise;
feature semantics unchanged.

Verified by CI against a real Postgres service container
(FRAUDGUARD_TEST_DATABASE_URL); not verified on the dev machine,
which has no Postgres — labelled as such in the gate record.
"""

from __future__ import annotations

import json
import math
import threading
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from fraudguard.features.history import CardSummary, HistoryRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transaction_history (
    transaction_id TEXT PRIMARY KEY,
    card_token TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    amount DOUBLE PRECISION NOT NULL,
    merchant_id TEXT NOT NULL,
    merchant_category TEXT NOT NULL,
    merch_lat DOUBLE PRECISION,
    merch_long DOUBLE PRECISION,
    decision TEXT
);
CREATE INDEX IF NOT EXISTS idx_history_card_cover
    ON transaction_history
    (card_token, timestamp, amount, merchant_id, merchant_category,
     merch_lat, merch_long);
CREATE TABLE IF NOT EXISTS decisions (
    transaction_id TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    card_token TEXT
);
CREATE TABLE IF NOT EXISTS card_profiles (
    card_token TEXT PRIMARY KEY,
    home_lat DOUBLE PRECISION,
    home_long DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS audit_log (
    transaction_id TEXT,
    event_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _connect(url: str):  # type: ignore[no-untyped-def]
    import psycopg

    return psycopg.connect(url, autocommit=True)


class _PgBase:
    def __init__(self, url: str) -> None:
        self.url = url
        self._local = threading.local()
        with self._conn.cursor() as cur:
            cur.execute(_SCHEMA)

    @property
    def _conn(self):  # type: ignore[no-untyped-def]
        conn = getattr(self._local, "conn", None)
        if conn is None or conn.closed:
            conn = _connect(self.url)
            self._local.conn = conn
        return conn


class PostgresHistoryStore(_PgBase):
    def append(self, record: HistoryRecord) -> bool:
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO transaction_history VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (transaction_id) DO NOTHING",
                self._row(record),
            )
            return cur.rowcount == 1

    def append_many(self, records: list[HistoryRecord]) -> int:
        inserted = 0
        with self._conn.cursor() as cur:
            for record in records:
                cur.execute(
                    "INSERT INTO transaction_history VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (transaction_id) DO NOTHING",
                    self._row(record),
                )
                inserted += cur.rowcount
        return inserted

    @staticmethod
    def _row(r: HistoryRecord) -> tuple[object, ...]:
        return (
            r.transaction_id, r.card_token,
            pd.Timestamp(r.timestamp).tz_convert("UTC").to_pydatetime(),
            r.amount, r.merchant_id, r.merchant_category,
            r.merch_lat, r.merch_long, r.decision,
        )

    def prior(
        self, card_token: str, before: pd.Timestamp, window_days: int = 30
    ) -> list[HistoryRecord]:
        start = pd.Timestamp(before) - pd.Timedelta(days=window_days)
        with self._conn.cursor() as cur:
            cur.execute(
                """SELECT transaction_id, card_token, timestamp, amount,
                          merchant_id, merchant_category, merch_lat,
                          merch_long, decision
                   FROM transaction_history
                   WHERE card_token=%s AND timestamp>%s AND timestamp<%s
                   ORDER BY timestamp, transaction_id""",
                (
                    card_token,
                    start.tz_convert("UTC").to_pydatetime(),
                    pd.Timestamp(before).tz_convert("UTC").to_pydatetime(),
                ),
            )
            rows = cur.fetchall()
        return [
            HistoryRecord(
                transaction_id=r[0], card_token=r[1],
                timestamp=pd.Timestamp(r[2]), amount=float(r[3]),
                merchant_id=r[4], merchant_category=r[5],
                merch_lat=r[6], merch_long=r[7], decision=r[8],
            )
            for r in rows
        ]

    def summary(self, card_token: str, before: pd.Timestamp) -> CardSummary:
        bound = pd.Timestamp(before).tz_convert("UTC").to_pydatetime()
        with self._conn.cursor() as cur:
            cur.execute(
                """SELECT COUNT(*), MIN(timestamp), AVG(LN(amount)),
                          AVG(LN(amount)*LN(amount)),
                          percentile_cont(0.5) WITHIN GROUP (ORDER BY amount)
                   FROM transaction_history
                   WHERE card_token=%s AND timestamp<%s""",
                (card_token, bound),
            )
            agg = cur.fetchone()
            n = int(agg[0])
            if n == 0:
                return CardSummary()
            cur.execute(
                """SELECT timestamp, merch_lat, merch_long
                   FROM transaction_history
                   WHERE card_token=%s AND timestamp<%s
                   ORDER BY timestamp DESC, transaction_id DESC LIMIT 1""",
                (card_token, bound),
            )
            prev = cur.fetchone()
            cur.execute(
                "SELECT DISTINCT merchant_id FROM transaction_history "
                "WHERE card_token=%s AND timestamp<%s",
                (card_token, bound),
            )
            merchants = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT DISTINCT merchant_category FROM transaction_history "
                "WHERE card_token=%s AND timestamp<%s",
                (card_token, bound),
            )
            categories = [r[0] for r in cur.fetchall()]
        log_mean = float(agg[2])
        log_var = max(float(agg[3]) - log_mean**2, 0.0)
        return CardSummary(
            history_depth=n,
            first_seen=pd.Timestamp(agg[1]),
            prev_timestamp=pd.Timestamp(prev[0]),
            prev_merch_lat=prev[1],
            prev_merch_long=prev[2],
            prior_amount_median=float(agg[4]),
            prior_log_mean=log_mean,
            prior_log_std=math.sqrt(log_var),
            seen_merchant_ids=frozenset(merchants),
            seen_categories=frozenset(categories),
        )


class PostgresApiStore(_PgBase):
    def get_decision(self, transaction_id: str) -> tuple[str, dict[str, Any]] | None:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT request_hash, response_json FROM decisions "
                "WHERE transaction_id=%s",
                (transaction_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return row[0], json.loads(row[1])

    def put_decision_and_history(
        self, transaction_id: str, request_hash: str,
        response: dict[str, Any], created_at: str,
        history_row: tuple[object, ...],
    ) -> None:
        # history_row timestamp arrives as ISO string from the API;
        # Postgres casts it to timestamptz.
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO decisions VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (transaction_id) DO NOTHING",
                (transaction_id, request_hash, json.dumps(response),
                 created_at, history_row[1]),
            )
            cur.execute(
                "INSERT INTO transaction_history VALUES "
                "(%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (transaction_id) DO NOTHING",
                history_row,
            )

    def card_home(self, card_token: str) -> tuple[float | None, float | None]:
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT home_lat, home_long FROM card_profiles WHERE card_token=%s",
                (card_token,),
            )
            row = cur.fetchone()
        return (None, None) if row is None else (row[0], row[1])

    def put_card_profile(self, card_token: str, lat: float, long: float) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO card_profiles VALUES (%s,%s,%s) "
                "ON CONFLICT (card_token) DO UPDATE SET home_lat=%s, home_long=%s",
                (card_token, lat, long, lat, long),
            )

    def erase_card(self, card_token: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self._conn.transaction(), self._conn.cursor() as cur:
            for table, col in (
                ("transaction_history", "card_token"),
                ("decisions", "card_token"),
                ("card_profiles", "card_token"),
            ):
                cur.execute(
                    f"DELETE FROM {table} WHERE {col}=%s", (card_token,)  # noqa: S608
                )
                counts[table] = cur.rowcount
        return counts

    def ping(self) -> bool:
        with self._conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True


class PostgresAuditSink(_PgBase):
    def write(self, event: dict[str, Any]) -> None:
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_log VALUES (%s,%s,%s)",
                (
                    event.get("transaction_id"),
                    json.dumps(event),
                    event.get("created_at", datetime.now(UTC).isoformat()),
                ),
            )
