"""Seeded synthetic fixture with the canonical (or raw Sparkov) schema.

Purpose: CI, leakage tests, and a reviewer's fresh clone must never
need Kaggle. The fixture plants the signals PRD §6 features target —
velocity bursts, night-time online purchases, amounts far above the
cardholder's norm, new merchants, far-from-home geography — so later
changes have signal to find in smoke tests.

It is a code-path and leakage-property testbed. **Never** use it for
model-quality claims.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from fraudguard.data.ingest import DEV_SECRET, derive_channel, hash_card_token, hash_merchant_id
from fraudguard.data.schema import CANONICAL_COLUMNS, validate_canonical, validate_raw

_CATEGORIES = (
    # The real Sparkov 14. Only grocery/misc/shopping carry a
    # _net/_pos channel suffix; the rest derive channel="unknown",
    # exactly as in the real data (59% of rows). The fixture mirrors
    # that instead of inventing suffixes the dataset does not have.
    "entertainment",
    "food_dining",
    "gas_transport",
    "grocery_net",
    "grocery_pos",
    "health_fitness",
    "home",
    "kids_pets",
    "misc_net",
    "misc_pos",
    "personal_care",
    "shopping_net",
    "shopping_pos",
    "travel",
)
_FIRST = ("Ada", "Ben", "Cora", "Dev", "Elif", "Finn", "Gia", "Hari", "Ines", "Jonas")
_LAST = ("Sharma", "Lee", "Garcia", "Khan", "Novak", "Smith", "Patel", "Brown", "Kim", "Ali")
_JOBS = ("Engineer", "Teacher", "Nurse", "Designer", "Analyst", "Chef", "Driver", "Writer")
_CITIES = (
    ("Austin", "TX"), ("Denver", "CO"), ("Miami", "FL"),
    ("Chicago", "IL"), ("Seattle", "WA"),
)

_START = pd.Timestamp("2020-01-01", tz="UTC")


def _txn_id(seed: int, index: int) -> str:
    return hashlib.sha256(f"fixture-{seed}-{index}".encode()).hexdigest()[:32]


def make_fixture(
    seed: int = 42,
    n_cards: int = 50,
    n_merchants: int = 40,
    n_days: int = 180,
    prevalence: float = 0.005,
    raw: bool = False,
) -> pd.DataFrame:
    """Generate a deterministic fixture frame.

    ``raw=True`` emits Sparkov-shaped columns (fake PII included) so
    ingestion itself is testable end-to-end without Kaggle; otherwise
    the canonical schema is emitted directly.
    """
    rng = np.random.default_rng(seed)

    # --- merchants -------------------------------------------------
    merch_category = rng.choice(_CATEGORIES, size=n_merchants)
    merch_lat = rng.uniform(25.0, 48.0, size=n_merchants)
    merch_long = rng.uniform(-122.0, -70.0, size=n_merchants)
    merchant_names = [f"fraud_fixture_merchant_{i:03d}" for i in range(n_merchants)]
    online_merchants = [i for i, c in enumerate(merch_category) if c.endswith("_net")]

    # --- card profiles ---------------------------------------------
    card_home_lat = rng.uniform(28.0, 45.0, size=n_cards)
    card_home_long = rng.uniform(-118.0, -73.0, size=n_cards)
    card_typical_amount = np.exp(rng.normal(np.log(45.0), 0.5, size=n_cards))
    card_rate_per_day = rng.uniform(1.5, 3.5, size=n_cards)
    # Each card habitually uses a small merchant subset near home.
    card_merchants: list[np.ndarray] = []
    for c in range(n_cards):
        dist = (merch_lat - card_home_lat[c]) ** 2 + (merch_long - card_home_long[c]) ** 2
        nearest = np.argsort(dist)[: max(6, n_merchants // 4)]
        card_merchants.append(rng.choice(nearest, size=min(8, len(nearest)), replace=False))

    rows: list[dict[str, object]] = []

    def add_row(card: int, ts: pd.Timestamp, merchant: int, amount: float, is_fraud: int) -> None:
        rows.append(
            {
                "card": card,
                "timestamp": ts,
                "merchant": merchant,
                "amount": round(float(max(amount, 0.5)), 2),
                "is_fraud": is_fraud,
            }
        )

    # --- legitimate traffic ----------------------------------------
    legit_count = 0
    for card in range(n_cards):
        n_txn = rng.poisson(card_rate_per_day[card] * n_days)
        for _ in range(n_txn):
            day = int(rng.integers(0, n_days))
            # Daytime-weighted hour.
            hour = int(np.clip(rng.normal(14.0, 4.0), 0, 23))
            ts = _START + pd.Timedelta(
                days=day, hours=hour, minutes=int(rng.integers(0, 60)),
                seconds=int(rng.integers(0, 60)),
            )
            merchant = int(rng.choice(card_merchants[card]))
            amount = float(np.exp(rng.normal(np.log(card_typical_amount[card]), 0.55)))
            add_row(card, ts, merchant, amount, 0)
            legit_count += 1

    # --- fraud episodes --------------------------------------------
    # Burst episodes sized to land near the target prevalence.
    target_fraud = max(1, round(legit_count * prevalence / (1.0 - prevalence)))
    # Stratify episode start days across the whole period so every
    # chronological split contains fraud (downstream calibration /
    # policy smoke tests need positives in each split); pure uniform
    # sampling can leave the test split with zero fraud by chance.
    n_episodes = max(1, int(np.ceil(target_fraud / 5.5)))
    episode_days = np.linspace(5, max(6, n_days - 3), n_episodes)
    rng.shuffle(episode_days)
    fraud_count = 0
    episode = 0
    while fraud_count < target_fraud:
        card = int(rng.integers(0, n_cards))
        burst = int(rng.integers(3, 9))
        start_day = int(episode_days[episode % n_episodes]) + int(rng.integers(0, 3))
        episode += 1
        start = _START + pd.Timedelta(
            days=start_day, hours=int(rng.integers(0, 4)), minutes=int(rng.integers(0, 60))
        )
        for b in range(burst):
            if fraud_count >= target_fraud:
                break
            ts = start + pd.Timedelta(minutes=int(rng.integers(0, 90)) + b * 11)
            merchant = int(rng.choice(online_merchants)) if online_merchants else int(
                rng.integers(0, n_merchants)
            )
            amount = float(card_typical_amount[card] * rng.uniform(4.0, 14.0))
            add_row(card, ts, merchant, amount, 1)
            fraud_count += 1

    frame = pd.DataFrame(rows).sort_values(["timestamp", "card"], kind="mergesort")
    frame = frame.reset_index(drop=True)
    frame["transaction_id"] = [_txn_id(seed, i) for i in range(len(frame))]

    if raw:
        return _to_raw(frame, seed, card_home_lat, card_home_long,
                       merchant_names, merch_category, merch_lat, merch_long)
    return _to_canonical(frame, card_home_lat, card_home_long,
                         merchant_names, merch_category, merch_lat, merch_long)


def _to_canonical(frame, card_home_lat, card_home_long,
                  merchant_names, merch_category, merch_lat, merch_long) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "transaction_id": frame["transaction_id"].astype(str),
            "card_token": [
                hash_card_token(f"fixture-card-{c}", DEV_SECRET) for c in frame["card"]
            ],
            "timestamp": pd.to_datetime(frame["timestamp"], utc=True),
            "amount": frame["amount"].astype("float64"),
            "merchant_id": [hash_merchant_id(merchant_names[m]) for m in frame["merchant"]],
            "merchant_category": [str(merch_category[m]) for m in frame["merchant"]],
            "channel": [derive_channel(str(merch_category[m])) for m in frame["merchant"]],
            "card_lat": [float(card_home_lat[c]) for c in frame["card"]],
            "card_long": [float(card_home_long[c]) for c in frame["card"]],
            "merch_lat": [float(merch_lat[m]) for m in frame["merchant"]],
            "merch_long": [float(merch_long[m]) for m in frame["merchant"]],
            "is_fraud": frame["is_fraud"].astype("int8"),
        }
    )
    out = out.sort_values(["timestamp", "transaction_id"], kind="mergesort").reset_index(drop=True)
    out = out[list(CANONICAL_COLUMNS)]
    validate_canonical(out)
    return out


def _to_raw(frame, seed, card_home_lat, card_home_long,
            merchant_names, merch_category, merch_lat, merch_long) -> pd.DataFrame:
    rng = np.random.default_rng(seed + 1)
    n = len(frame)
    cards = frame["card"].to_numpy()
    merchants = frame["merchant"].to_numpy()
    timestamps = pd.to_datetime(frame["timestamp"], utc=True)
    out = pd.DataFrame(
        {
            "trans_date_trans_time": timestamps.dt.strftime("%Y-%m-%d %H:%M:%S"),
            "cc_num": [f"400000000000{c:04d}" for c in cards],
            "merchant": [merchant_names[m] for m in merchants],
            "category": [str(merch_category[m]) for m in merchants],
            "amt": frame["amount"].astype("float64"),
            "first": [_FIRST[c % len(_FIRST)] for c in cards],
            "last": [_LAST[c % len(_LAST)] for c in cards],
            "gender": ["F" if c % 2 else "M" for c in cards],
            "street": [f"{100 + c} Fixture Street" for c in cards],
            "city": [_CITIES[c % len(_CITIES)][0] for c in cards],
            "state": [_CITIES[c % len(_CITIES)][1] for c in cards],
            "zip": [f"{10000 + c}" for c in cards],
            "lat": [float(card_home_lat[c]) for c in cards],
            "long": [float(card_home_long[c]) for c in cards],
            "city_pop": [int(rng.integers(1_000, 500_000)) for _ in range(n)],
            "job": [_JOBS[c % len(_JOBS)] for c in cards],
            "dob": [f"19{60 + c % 40:02d}-01-15" for c in cards],
            "trans_num": frame["transaction_id"].astype(str),
            "unix_time": (timestamps.astype("int64") // 10**9).astype("int64"),
            "merch_lat": [float(merch_lat[m]) for m in merchants],
            "merch_long": [float(merch_long[m]) for m in merchants],
            "is_fraud": frame["is_fraud"].astype("int64"),
        }
    )
    validate_raw(out)
    return out
