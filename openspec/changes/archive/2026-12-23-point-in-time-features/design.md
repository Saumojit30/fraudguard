# Design: point-in-time features

Source: PRD §6 (features, trust boundary, parity, history store),
§11 (leakage tests), §13.1 (server-derived channel). Change 1 facts
this design builds on: canonical frame in
`data/processed/transactions.parquet`, channel unknown for 59% of
rows, splits frozen in `data/processed/split_manifest.json`.

## Core semantics (both paths, no exceptions)

- **Prior** means `timestamp < current_timestamp` (strict), same
  `card_token`. The current row never contributes to its own
  features; same-timestamp rows do not see each other.
- Windows are `(t - window, t)`: a prior transaction exactly
  `window` old is excluded.
- Features are computed from history **regardless of split
  boundaries** — a tune-split transaction legitimately sees
  train-split history, exactly as production would. What never
  crosses a boundary is a fitted statistic (Change 3) or a label.
- Labels are never feature inputs in this change. (The label-derived
  merchant fraud-rate feature is deferred to Change 3 under the
  30-day label-lag rule, default off.)

## Feature schema `fs-1`

Transaction features (from the request/canonical row itself):

| Feature | Definition | NaN policy |
|---|---|---|
| `log_amount` | `log1p(amount)` | never NaN (amount > 0 validated) |
| `hour_sin`, `hour_cos` | cyclical hour-of-day (UTC) | never NaN |
| `day_of_week` | 0=Mon … 6=Sun | never NaN |
| `is_weekend`, `is_night` | Sat/Sun; hour < 6 | never NaN |
| `merchant_category` | categorical, passthrough | never NaN |
| `channel` | derived from category suffix (Change 1 rule) | `unknown` is a value, not NaN |
| `log_geo_distance_km` | `log1p(haversine(card home, merchant))` | NaN if merchant coords missing |

History features (prior transactions of this card only):

| Feature | Definition | Cold start (no prior) |
|---|---|---|
| `velocity_count_1h/24h/7d/30d` | count of prior txns in window | 0 |
| `velocity_sum_1h/24h/7d/30d` | sum of prior amounts in window | 0.0 |
| `minutes_since_prev_txn` | log1p minutes since previous txn | NaN |
| `amount_ratio_to_prior_median` | amount / median prior amount | NaN |
| `log_amount_zscore_prior` | (log amount − prior mean log) / prior std log | NaN if < 2 prior or std = 0 |
| `merchant_novelty` | 1 if card never used this merchant before | 1 |
| `category_novelty` | 1 if card never used this category before | 1 |
| `distinct_merchants_24h` | distinct merchants in prior 24h | 0 |
| `distinct_categories_24h` | distinct categories in prior 24h | 0 |
| `geo_velocity_kmh` | haversine(prev merchant, merchant) / hours since prev, capped at 2000 | NaN if no prev, dt = 0, or coords missing |
| `history_depth` | total prior transaction count | 0 |
| `days_since_first_seen` | days since card's first prior txn | NaN |
| `is_first_transaction` | history_depth == 0 | 1 |

Rationale for the cold-start column: counts/sums/distinct are truly
zero when there is no history, so 0 is honest; ratios, deviations,
and elapsed times are *undefined*, so they are NaN and
`is_first_transaction` + `history_depth` let the model distinguish
"new card" from "quiet card". Treating absence as zero risk would be
the silent failure PRD §6.2 forbids.

## Offline path

Input: canonical frame sorted by `(card_token, timestamp,
transaction_id)`. Implementation strategy per feature family, all
keyed by card:

- Velocity counts/sums: per-card `searchsorted` on prior timestamps
  for window boundaries + cumulative sums — O(n log n), no rolling
  apply.
- Time since prev, novelty, history depth, days since first:
  groupby shift / cumcount / first-occurrence flags.
- Amount median ratio: expanding median of prior amounts per card.
  Benchmark-gated (proposal Decision 3): if pandas groupby-expanding
  median over 1.85M rows blows the budget, fall back to a per-card
  two-heap or drop to z-score only, with the measurement recorded.
- Log-amount z-score: cumulative sum / sum-of-squares per card
  (prior-only via shift), closed-form mean/std.
- Distinct counts 24h: per-card two-pointer sliding window with a
  Counter. Benchmark-gated (Decision 1).
- Geo: vectorized haversine; geo-velocity from shifted merchant
  coords + elapsed time.

Output: one row per input transaction (same order as canonical
frame), `transaction_id`, `split` carried through from the frozen
manifest, all `fs-1` columns, plus `is_fraud` for training
convenience. Build report JSON: rows, wall time, per-feature null
rate, feature-schema version, dataset hash (must match the split
manifest's — refuse to build features against a different dataset
than the splits were derived from).

## Online path and history store

`HistoryStore` interface:

```python
class HistoryStore(Protocol):
    def append(self, txn: HistoryRecord) -> bool: ...   # False if duplicate id
    def prior(self, card_token: str, before: Timestamp,
              window_days: int = 30) -> list[HistoryRecord]: ...
    def card_summary(self, card_token: str, before: Timestamp) -> CardSummary: ...
```

- `HistoryRecord`: transaction_id, card_token, timestamp, amount,
  merchant_id, merchant_category, merch_lat, merch_long, decision
  (nullable until Change 5; simulator/offline seeding leaves it null).
- `CardSummary`: history_depth, first_seen, last_txn (timestamp,
  merchant coords), prior amount median/mean/std inputs, seen
  merchants/categories — everything the online feature function
  needs that a 30-day window query cannot answer (novelty and
  amount deviation are all-history, not 30-day).
- SQLite implementation now: table `transaction_history` with
  primary key `transaction_id` (idempotent append via
  `INSERT OR IGNORE`), index on `(card_token, timestamp)`.
  Summary aggregates computed by SQL over the card's rows; at
  portfolio scale (~1,850 rows/card) this is milliseconds.
- The online feature function is pure:
  `compute_features(request, prior_rows, summary) -> dict` using the
  same definitions module as offline. No feature logic lives in SQL.

**Parity contract:** replaying canonical rows in timestamp order —
seed store empty, for each row compute online features from the
store, then append the row — yields the offline feature vector for
that row (float tolerance 1e-9 relative). Proven on the full fixture
and on a sampled slice of real data. Note the summary aggregates
(median etc.) must be computed over strictly-prior rows in both
paths; the append-after-score order is what guarantees it online.

## What this change deliberately does not do

- No encoding/scaling/imputation (Change 3 pipelines own fitted
  statistics; this change emits raw features + NaNs).
- No label-derived features (Change 3 decision, label-lag rule).
- No API, no Redis, no Postgres yet (Changes 5/7 behind the
  interface).
- No feature selection based on test-split performance. Sanity
  checks (fraud-vs-legit medians) are reported, not optimized
  against; selection happens on tune in Change 3 if at all.

## Alternatives considered

- **Pandas rolling-on-time groupby for everything:** simpler to
  write, but `rolling(window='24h', on='timestamp')` per group with
  custom aggregations is slow and its closed-interval semantics are
  easy to get subtly wrong vs. the online path. searchsorted +
  cumsum makes window semantics explicit and identical.
- **SQLAlchemy now:** deferred (Decision 2). The interface is the
  contract; the SQLite implementation is ~100 lines of stdlib.
- **Precomputing card summaries incrementally** (materialized
  aggregates updated on append): the production answer at scale,
  but premature here; query-time aggregation over ~1,850 rows/card
  is well inside the PRD §12 latency budget. Documented as the
  scaling path if the history-query budget is ever threatened.
- **Including same-timestamp priors** (order by transaction_id):
  rejected — within-second order is unknowable at authorization
  time, and offline/online parity would depend on tie-breaking
  luck.
