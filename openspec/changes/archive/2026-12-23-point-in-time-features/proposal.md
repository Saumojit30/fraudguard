# Point-in-time features — the heart of the project

## Why

PRD §6, §11. Change 1 delivered trustworthy split data. This change
builds the thing that differentiates FraudGuard from a model zoo on
raw columns: **server-side cardholder-history features** (velocity,
amount deviation, merchant novelty, geo-velocity) computed strictly
from transactions *before* the current one, with **one shared feature
definition** executed offline for training and online for serving,
and a parity test proving the two agree.

Training/serving skew and future leakage are the two classic ways
fraud models look great offline and fail in production. This change
treats both as defect classes with dedicated tests, not as hopes.

## What Changes

- `src/fraudguard/features/definitions.py` — feature schema `fs-1`:
  ordered `FEATURE_COLUMNS`, per-feature metadata (name, dtype,
  window, description, NaN policy), pure per-transaction feature
  computation from (request fields + prior history).
- `src/fraudguard/features/offline.py` — vectorized/per-card feature
  build over the full canonical frame; writes
  `data/processed/features.parquet` (gitignored) with a build report
  (rows, timing, per-feature null rates).
- `src/fraudguard/features/history.py` — history-store interface +
  SQLite implementation (stdlib `sqlite3`, no new dependency):
  `transaction_history` table indexed on `(card_token, timestamp)`,
  append-after-decision semantics, idempotent append by
  `transaction_id`, prior-history queries for the online path.
  Postgres arrives with the API/deployment changes behind the same
  interface.
- `src/fraudguard/features/online.py` — online path: request +
  history-store query → identical feature vector via the shared
  definitions.
- Tests: hand-computed feature values on a crafted frame,
  current-row exclusion, same-timestamp semantics, cold start,
  future-invariance (appending/shuffling future rows and labels does
  not change earlier features), offline/online parity replay on the
  fixture, history-store append/query/idempotency.

Feature set v1 (`fs-1`, exact definitions in design.md):
transaction features (log amount, hour sin/cos, day-of-week, weekend,
night, category, server-derived channel, log geo-distance home→
merchant) and history features (velocity counts/sums 1h/24h/7d/30d,
time since previous transaction, amount ratio to prior median,
log-amount z-score vs. prior history, merchant/category novelty,
distinct merchants/categories in 24h, geo-velocity from previous
merchant, history depth, days since first seen, first-transaction
flag).

## Decisions framed for approval (recommendations are the defaults)

1. **Distinct-count features** (`distinct_merchants_24h`,
   `distinct_categories_24h`) are the expensive ones offline.
   Recommendation: keep them, with a benchmark gate — offline build
   on the real 1.85M rows must finish in < 10 minutes on this VM or
   the features are dropped/replaced and the PRD amended with the
   measured reason.
2. **History store technology:** stdlib SQLite now behind an
   interface; SQLAlchemy + Postgres in the API/deployment changes.
   Recommendation: yes — no dependency before it earns its place.
3. **Amount deviation:** both `amount_ratio_to_prior_median` and
   log-amount z-score vs. prior mean/std, subject to the same
   benchmark gate for the expanding-median cost.

## Out of scope

- Model training, encoding, scaling, imputation (Change 3) — features
  are emitted raw with documented NaN policy; LightGBM consumes NaN
  natively, the logistic baseline imputes inside its pipeline.
- Merchant prior-fraud-rate feature: label-derived, needs the
  30-day label-availability lag rule; default off, decided in
  Change 3 (PRD §5).
- API endpoints (Change 5), Redis cache, device/IP features (not in
  the dataset — inventing them would be training/serving fiction).

## Threats to validity

- **Counterfactual history:** offline history contains fraud
  transactions a live system would have blocked; velocity features
  are therefore slightly optimistic vs. production. Stated, not
  "fixed" by inventing data (PRD §4.3).
- **Same-timestamp semantics:** prior means *strictly before* the
  current timestamp in both paths. Same-second transactions do not
  see each other. This is a deliberate, documented choice — order
  within a second is not knowable at authorization time — and parity
  depends on both paths honouring it.
- **Static home coordinates:** Sparkov cardholders never move; the
  geo-distance feature is cleaner than reality. Noted for the README
  limitations.
- **Fixture parity ≠ real-data parity:** parity is proven on the
  fixture replay; the real-data build is verified by summary
  statistics, null rates, and fraud-vs-legit feature medians, plus a
  sampled online replay against real rows.
- **Performance unknowns:** expanding median and distinct counts over
  1.85M rows are benchmark-gated (Decision 1/3), not assumed fast.

## Acceptance gate

1. `pytest` green including parity, future-invariance, current-row
   exclusion, cold-start, and hand-computed-value tests; `ruff`
   clean; `openspec validate --all` passes.
2. Offline build on real data completes within the benchmark budget
   (< 10 min) and writes `features.parquet` + build report; null
   rates and fraud-vs-legit medians reported and sanity-checked
   (velocity and amount-deviation medians higher for fraud — if not,
   investigate before proceeding, do not tune features to the test
   split).
3. Sampled online replay on real rows (seeded history) matches
   offline features within float tolerance.
