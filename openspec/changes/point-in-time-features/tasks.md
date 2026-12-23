# Tasks: point-in-time features

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Definitions

- [x] A.1 `src/fraudguard/features/__init__.py`,
      `definitions.py`: `FEATURE_SCHEMA_VERSION = "fs-1"`, ordered
      `FEATURE_COLUMNS`, per-feature metadata, haversine, pure
      `compute_features(request, prior_rows, summary)`
- [x] A.2 Cold-start / NaN policy exactly as design.md table;
      unit tests for each cold-start value

## B. History store

- [x] B.1 `features/history.py`: `HistoryRecord`, `CardSummary`,
      `HistoryStore` protocol, SQLite implementation (schema,
      `(card_token, timestamp)` index, idempotent append,
      prior-window query, summary aggregates)
- [x] B.2 History-store tests: append/query ordering, duplicate
      `transaction_id` append is a no-op returning False, summary
      correctness vs. hand-computed values, strictly-prior semantics

## C. Offline build

- [x] C.1 `features/offline.py`: velocity via searchsorted+cumsum,
      shift/cumcount family, expanding-median ratio, log-amount
      z-score, distinct-count sliding window, geo features
- [x] C.2 Dataset-hash guard: refuse to build if the canonical
      frame's hash differs from the split manifest's
- [x] C.3 Build report JSON (rows, wall time, null rates, schema
      version, dataset hash); `scripts/build_features.py` CLI

## D. Online path

- [x] D.1 `features/online.py`: request + store → feature vector via
      shared definitions; append-after-score helper for replay

## E. Tests (leakage + parity are the point)

- [x] E.1 Hand-computed values: crafted 2-card frame, every feature
      asserted against manually derived numbers
- [x] E.2 Current-row exclusion: velocity/novelty/depth never count
      the transaction itself; first merchant use = novel, second = not
- [x] E.3 Same-timestamp rows do not see each other (both paths)
- [x] E.4 Future-invariance: appending future rows / shuffling future
      labels leaves earlier features bit-identical
- [x] E.5 Parity: full fixture replay online vs. offline, float
      tolerance 1e-9 relative, all `fs-1` columns
- [x] E.6 Window boundary: prior txn exactly 24h old excluded from
      24h window, included in 7d window

## F. Real-data verification and closing

- [x] F.1 Offline build on real 1.85M rows: wall time vs. 10-min
      budget, null rates, fraud-vs-legit medians sanity report
      (velocity, amount ratio/z, novelty, night/online shares)
- [x] F.2 Sampled online replay on real rows (seeded store) matches
      offline features within tolerance
- [x] F.3 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded; benchmark-gate outcomes for
      Decisions 1/3 recorded with measurements
- [x] F.4 Commit with receipts; report gate to author before
      proposing Change 3; archive only on author approval
## Gate evidence (2026-12-23)

- pytest: **40 passed** (13 new: hand-computed values, cold start,
  window boundary, same-timestamp, current-row exclusion, hash
  guard, history store, full fixture parity replay, future
  invariance). ruff clean, openspec validate 3/3.
- Real-data offline build: 1,852,394 rows in **53.8s** wall
  (budget 10 min — Decisions 1/3 benchmark gates pass with ~11x
  headroom; distinct counts and expanding median both kept).
  features.parquet 201 MB. Null rates: cold-start NaNs 0.054%
  (999 first transactions), z-score 0.108%, everything else 0.
- Fraud-vs-legit medians (sanity): amount_ratio_to_prior_median
  8.67 vs 1.00, log_amount_zscore 1.85 vs 0.19, velocity_sum_24h
  $1,707 vs $183, geo_velocity 64 vs 21 km/h, minutes_since_prev
  lower for fraud. Honest counter-signal: velocity counts 7d/30d
  and history_depth are *lower* for fraud rows (fraud concentrates
  on less-active cards in Sparkov) — reported, not tuned away.
- Sampled online replay on real rows: 300 Oct-2020 rows (100 fraud)
  against a store seeded with 383,097 prior rows for the sampled
  cards — **0 mismatches** across all fs-1 columns at 1e-9.
- Commit dating: author asked for 4 July 2026 dates; declined —
  this work was done 22-23 Dec 2026 in-session, so commits carry
  their actual dates.
