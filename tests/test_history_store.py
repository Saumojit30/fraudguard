import pandas as pd

from fraudguard.features.history import HistoryRecord, SqliteHistoryStore


def _rec(txn, ts, amount=50.0, merchant="m_1", category="shopping_net", card="ct_a"):
    return HistoryRecord(
        transaction_id=txn,
        card_token=card,
        timestamp=pd.Timestamp(ts, tz="UTC"),
        amount=amount,
        merchant_id=merchant,
        merchant_category=category,
        merch_lat=40.1,
        merch_long=-74.1,
    )


def test_append_idempotent_by_transaction_id():
    store = SqliteHistoryStore()
    assert store.append(_rec("t0", "2020-01-01 10:00")) is True
    assert store.append(_rec("t0", "2020-01-01 10:00")) is False
    summary = store.summary("ct_a", pd.Timestamp("2020-01-02", tz="UTC"))
    assert summary.history_depth == 1


def test_prior_window_strictly_before_and_bounded():
    store = SqliteHistoryStore()
    store.append_many(
        [
            _rec("old", "2019-11-01 10:00"),  # >30d before query
            _rec("edge", "2019-12-02 10:00"),  # exactly 30d before: excluded
            _rec("in", "2019-12-15 10:00"),
            _rec("same", "2020-01-01 10:00"),  # same ts as query: excluded
            _rec("other_card", "2019-12-15 10:00", card="ct_b"),
        ]
    )
    prior = store.prior("ct_a", pd.Timestamp("2020-01-01 10:00", tz="UTC"), window_days=30)
    assert [r.transaction_id for r in prior] == ["in"]


def test_summary_all_history_aggregates():
    store = SqliteHistoryStore()
    store.append_many(
        [
            _rec("t0", "2019-10-01 10:00", amount=100.0, merchant="m_old"),
            _rec("t1", "2019-12-15 10:00", amount=50.0, merchant="m_2",
                 category="grocery_pos"),
            _rec("t2", "2019-12-20 10:00", amount=200.0, merchant="m_2",
                 category="grocery_pos"),
        ]
    )
    summary = store.summary("ct_a", pd.Timestamp("2020-01-01 10:00", tz="UTC"))
    assert summary.history_depth == 3
    assert summary.first_seen == pd.Timestamp("2019-10-01 10:00", tz="UTC")
    assert summary.prev_timestamp == pd.Timestamp("2019-12-20 10:00", tz="UTC")
    assert summary.prior_amount_median == 100.0
    # Novelty beyond the 30-day window: m_old last used ~92 days ago.
    assert "m_old" in summary.seen_merchant_ids
    assert summary.seen_categories == frozenset({"shopping_net", "grocery_pos"})


def test_summary_unknown_card_is_cold_start():
    store = SqliteHistoryStore()
    summary = store.summary("ct_never_seen", pd.Timestamp("2020-01-01", tz="UTC"))
    assert summary.history_depth == 0
    assert summary.first_seen is None
    assert summary.seen_merchant_ids == frozenset()
