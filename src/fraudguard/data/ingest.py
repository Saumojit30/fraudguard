"""Ingestion: raw Sparkov CSVs -> canonical, PII-free transaction table.

Contract (openspec change data-ingestion-and-splits/design.md):
PII dropped at the boundary, ``cc_num`` HMAC-hashed to ``card_token``
and never persisted raw, channel derived from category suffix, UTC
timestamps, sorted output, measured ingestion report. Re-running on
the same files produces identical output.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from fraudguard.data.schema import (
    CANONICAL_COLUMNS,
    PII_COLUMNS,
    validate_canonical,
    validate_raw,
)

#: Development-only HMAC secret for the synthetic fixture. Refused for
#: real data: hashing real card numbers under a published secret would
#: make tokens reversible by dictionary attack.
DEV_SECRET = "fraudguard-dev-secret-do-not-use-on-real-data"  # noqa: S105 (dev only, guarded)

SECRET_ENV_VAR = "FRAUDGUARD_HMAC_SECRET"
RAW_FILES = ("fraudTrain.csv", "fraudTest.csv")


class IngestionError(RuntimeError):
    """Raised when ingestion cannot proceed safely."""


@dataclass
class IngestionReport:
    files: dict[str, dict[str, object]] = field(default_factory=dict)
    rows_in: int = 0
    rows_out: int = 0
    fraud_count: int = 0
    fraud_rate: float = 0.0
    date_min: str = ""
    date_max: str = ""
    distinct_cards: int = 0
    distinct_merchants: int = 0
    channel_counts: dict[str, int] = field(default_factory=dict)
    dropped_columns: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def hash_card_token(cc_num: str, secret: str) -> str:
    """HMAC-SHA256 card token. Raw card numbers are never persisted."""
    digest = hmac.new(secret.encode(), str(cc_num).encode(), hashlib.sha256).hexdigest()
    return f"ct_{digest[:32]}"


def hash_merchant_id(merchant: str) -> str:
    digest = hashlib.sha256(str(merchant).encode()).hexdigest()
    return f"m_{digest[:16]}"


def derive_channel(category: str) -> str:
    if category.endswith("_net"):
        return "online"
    if category.endswith("_pos"):
        return "pos"
    return "unknown"


def _resolve_secret(secret: str | None) -> str:
    resolved = secret if secret is not None else os.environ.get(SECRET_ENV_VAR)
    if not resolved:
        raise IngestionError(
            f"no HMAC secret configured: pass secret= or set {SECRET_ENV_VAR}. "
            "Refusing to hash real card numbers without a secret."
        )
    if resolved == DEV_SECRET:
        raise IngestionError(
            "refusing to ingest real data with the development HMAC secret; "
            f"set a real secret via {SECRET_ENV_VAR}."
        )
    return resolved


def canonicalize(raw: pd.DataFrame, secret: str) -> pd.DataFrame:
    """Convert a validated raw frame to the canonical schema."""
    validate_raw(raw)
    out = pd.DataFrame(
        {
            "transaction_id": raw["trans_num"].astype(str),
            "card_token": [hash_card_token(c, secret) for c in raw["cc_num"].astype(str)],
            "timestamp": pd.to_datetime(raw["trans_date_trans_time"], utc=True),
            "amount": raw["amt"].astype("float64"),
            "merchant_id": [hash_merchant_id(m) for m in raw["merchant"].astype(str)],
            "merchant_category": raw["category"].astype(str),
            "channel": [derive_channel(c) for c in raw["category"].astype(str)],
            "card_lat": raw["lat"].astype("float64"),
            "card_long": raw["long"].astype("float64"),
            "merch_lat": raw["merch_lat"].astype("float64"),
            "merch_long": raw["merch_long"].astype("float64"),
            "is_fraud": raw["is_fraud"].astype("int8"),
        }
    )
    out = out.sort_values(["timestamp", "transaction_id"], kind="mergesort").reset_index(drop=True)
    out = out[list(CANONICAL_COLUMNS)]
    validate_canonical(out)
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest(
    raw_dir: str | Path,
    out_dir: str | Path,
    secret: str | None = None,
) -> IngestionReport:
    """Ingest fraudTrain.csv + fraudTest.csv from ``raw_dir``.

    Writes ``transactions.parquet`` and ``ingestion_report.json`` to
    ``out_dir``. Refuses missing/dev HMAC secret before reading any
    card numbers.
    """
    resolved_secret = _resolve_secret(secret)
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)

    frames: list[pd.DataFrame] = []
    report = IngestionReport(dropped_columns=list(PII_COLUMNS))
    for name in RAW_FILES:
        path = raw_dir / name
        if not path.exists():
            raise IngestionError(f"missing raw file: {path} (run scripts/download_data.py)")
        frame = pd.read_csv(path, dtype={"cc_num": str, "trans_num": str, "zip": str})
        validate_raw(frame)
        report.files[name] = {"sha256": _sha256_file(path), "rows": int(len(frame))}
        report.rows_in += int(len(frame))
        frames.append(frame)

    canonical = canonicalize(pd.concat(frames, ignore_index=True), resolved_secret)

    out_dir.mkdir(parents=True, exist_ok=True)
    canonical.to_parquet(out_dir / "transactions.parquet", index=False)

    report.rows_out = int(len(canonical))
    report.fraud_count = int(canonical["is_fraud"].sum())
    report.fraud_rate = float(canonical["is_fraud"].mean()) if len(canonical) else 0.0
    report.date_min = str(canonical["timestamp"].min())
    report.date_max = str(canonical["timestamp"].max())
    report.distinct_cards = int(canonical["card_token"].nunique())
    report.distinct_merchants = int(canonical["merchant_id"].nunique())
    report.channel_counts = {
        str(k): int(v) for k, v in canonical["channel"].value_counts().sort_index().items()
    }
    (out_dir / "ingestion_report.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n")
    return report
