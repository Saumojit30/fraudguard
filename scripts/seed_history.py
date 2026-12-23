"""Seed API history store + card profiles from processed data.

Usage: .venv/bin/python scripts/seed_history.py [--db artifacts/fraudguard.db]
       [--splits train,tune,calibrate,policy]

Seeds transactions from the given splits (default: everything
before test, so test transactions can be scored against realistic
history) and each card's home coordinates into card_profiles.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.api.stores import ApiStore
from fraudguard.features.history import HistoryRecord, SqliteHistoryStore


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/processed")
    parser.add_argument("--db", default="artifacts/fraudguard.db")
    parser.add_argument("--splits", default="train,tune,calibrate,policy")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    feats = pd.read_parquet(data_dir / "features.parquet", columns=["transaction_id", "split"])
    canonical = pd.read_parquet(data_dir / "transactions.parquet")
    df = canonical.merge(feats, on="transaction_id", how="left")
    wanted = set(args.splits.split(","))
    seed = df[df["split"].isin(wanted)].sort_values(["timestamp", "transaction_id"])
    print(f"Seeding {len(seed)} transactions from splits {sorted(wanted)}")

    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    store = SqliteHistoryStore(args.db)
    # Bulk-load fast path: no fsync, indexes rebuilt after load.
    # (Change 5 seed took ~6.4 min without this.)
    import sqlite3

    raw = sqlite3.connect(args.db)
    raw.execute("PRAGMA synchronous=OFF")
    raw.execute("PRAGMA journal_mode=MEMORY")
    raw.execute("DROP INDEX IF EXISTS idx_history_card_ts")
    raw.execute("DROP INDEX IF EXISTS idx_history_card_cover")
    raw.commit()
    raw.close()
    records = [
        HistoryRecord(
            transaction_id=str(r.transaction_id), card_token=str(r.card_token),
            timestamp=pd.Timestamp(r.timestamp), amount=float(r.amount),
            merchant_id=str(r.merchant_id), merchant_category=str(r.merchant_category),
            merch_lat=float(r.merch_lat), merch_long=float(r.merch_long),
        )
        for r in seed.itertuples()
    ]
    inserted = 0
    for i in range(0, len(records), 50_000):
        inserted += store.append_many(records[i:i + 50_000])
    print(f"Inserted {inserted} history rows")
    raw = sqlite3.connect(args.db)
    raw.execute(
        "CREATE INDEX IF NOT EXISTS idx_history_card_ts "
        "ON transaction_history (card_token, timestamp)"
    )
    raw.execute(
        "CREATE INDEX IF NOT EXISTS idx_history_card_cover "
        "ON transaction_history (card_token, timestamp, amount, "
        "merchant_id, merchant_category, merch_lat, merch_long)"
    )
    raw.execute("PRAGMA journal_mode=WAL")
    raw.commit()
    raw.close()
    print("Indexes rebuilt")

    api_store = ApiStore(args.db)
    profiles = df.groupby("card_token")[["card_lat", "card_long"]].first()
    for card_token, row in profiles.iterrows():
        api_store.put_card_profile(str(card_token), float(row.card_lat), float(row.card_long))
    print(f"Seeded {len(profiles)} card profiles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
