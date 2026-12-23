"""API-side stores: decisions (idempotency), card profiles, audit queue."""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
from pathlib import Path
from typing import Any, Protocol

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    transaction_id TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    card_token TEXT
);
CREATE TABLE IF NOT EXISTS card_profiles (
    card_token TEXT PRIMARY KEY,
    home_lat REAL,
    home_long REAL
);
CREATE TABLE IF NOT EXISTS audit_log (
    transaction_id TEXT,
    event_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class ApiStore:
    """Decisions + card profiles in the same SQLite file as history."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._lock = threading.Lock()  # writes only
        self._local = threading.local()
        self._conn.executescript(_SCHEMA)
        # Migration-safe: pre-Change-7 DBs lack decisions.card_token.
        cols = [r[1] for r in self._conn.execute("PRAGMA table_info(decisions)")]
        if "card_token" not in cols:
            self._conn.execute("ALTER TABLE decisions ADD COLUMN card_token TEXT")
        self._conn.commit()

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA cache_size=-64000")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    def get_decision(self, transaction_id: str) -> tuple[str, dict[str, Any]] | None:
        if True:
            row = self._conn.execute(
                "SELECT request_hash, response_json FROM decisions WHERE transaction_id=?",
                (transaction_id,),
            ).fetchone()
        if row is None:
            return None
        return str(row[0]), json.loads(row[1])

    def put_decision(
        self, transaction_id: str, request_hash: str, response: dict[str, Any], created_at: str
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,NULL)",
                (transaction_id, request_hash, json.dumps(response), created_at),
            )
            self._conn.commit()

    def put_decision_and_history(
        self, transaction_id: str, request_hash: str,
        response: dict[str, Any], created_at: str,
        history_row: tuple[object, ...],
    ) -> None:
        """Decision record + history append in ONE transaction/commit.

        Two separate commits per request measured as a major share
        of client latency on this disk (Change 6 profiling).
        """
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?)",
                (transaction_id, request_hash, json.dumps(response),
                 created_at, history_row[1]),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO transaction_history "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                history_row,
            )
            self._conn.commit()

    def card_home(self, card_token: str) -> tuple[float | None, float | None]:
        if True:
            row = self._conn.execute(
                "SELECT home_lat, home_long FROM card_profiles WHERE card_token=?",
                (card_token,),
            ).fetchone()
        if row is None:
            return None, None
        return (
            None if row[0] is None else float(row[0]),
            None if row[1] is None else float(row[1]),
        )

    def put_card_profile(self, card_token: str, lat: float, long: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO card_profiles VALUES (?,?,?)",
                (card_token, lat, long),
            )
            self._conn.commit()

    def erase_card(self, card_token: str) -> dict[str, int]:
        """GDPR-style erasure (PRD §15): history + decisions + profile.

        The append-only audit stream is NOT rewritten; audit events
        carry tokens/amounts/decisions only, no PII. Tension
        documented in README.
        """
        counts: dict[str, int] = {}
        with self._lock:
            for table in ("transaction_history", "decisions", "card_profiles"):
                cur = self._conn.execute(
                    f"DELETE FROM {table} WHERE card_token=?", (card_token,)  # noqa: S608
                )
                counts[table] = cur.rowcount
            self._conn.commit()
        return counts

    def ping(self) -> bool:
        self._conn.execute("SELECT 1").fetchone()
        return True


class AuditSink(Protocol):
    def write(self, event: dict[str, Any]) -> None: ...


class SqliteAuditSink:
    def __init__(self, path: str | Path) -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._lock = threading.Lock()

    def write(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log VALUES (?,?,?)",
                (event.get("transaction_id"), json.dumps(event), event.get("created_at", "")),
            )
            self._conn.commit()


class AuditWriter:
    """Bounded queue + JSONL outbox. Scoring never blocks on audit;
    loss is counted, never silent (PRD §13.3)."""

    def __init__(
        self, sink: AuditSink, outbox_path: str | Path, maxsize: int = 10_000
    ) -> None:
        self._sink = sink
        self._outbox = Path(outbox_path)
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=maxsize)
        self.dropped = 0
        self.spilled = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def enqueue(self, event: dict[str, Any]) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self.dropped += 1

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    def _run(self) -> None:
        while not self._stop.is_set() or not self._queue.empty():
            try:
                event = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._sink.write(event)
            except Exception:
                self.spilled += 1
                try:
                    self._outbox.parent.mkdir(parents=True, exist_ok=True)
                    with self._outbox.open("a") as fh:
                        fh.write(json.dumps(event) + "\n")
                except Exception:
                    self.dropped += 1
            finally:
                self._queue.task_done()

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until queued events are processed (tests/shutdown)."""
        import time

        deadline = time.time() + timeout
        while self._queue.unfinished_tasks and time.time() < deadline:
            time.sleep(0.01)

    def close(self) -> None:
        self.flush()
        self._stop.set()
        self._thread.join(timeout=2)
