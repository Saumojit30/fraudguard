# Tasks: point-in-time features

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Definitions

- [ ] A.1 `src/fraudguard/features/__init__.py`,
      `definitions.py`: `FEATURE_SCHEMA_VERSION = "fs-1"`, ordered
      `FEATURE_COLUMNS`, per-feature metadata, haversine, pure
      `compute_features(request, prior_rows, summary)`
- [ ] A.2 Cold-start / NaN policy exactly as design.md table;
      unit tests for each cold-start value

## B. History store

- [ ] B.1 `features/history.py`: `HistoryRecord`, `CardSummary`,
      `HistoryStore` protocol, SQLite implementation (schema,
      `(card_token, timestamp)` index, idempotent append,
      prior-window query, summary aggregates)
- [ ] B.2 History-store tests: append/query ordering, duplicate
      `transaction_id` append is a no-op returning False, summary
      correctness vs. hand-computed values, strictly-prior semantics

## C. Offline build

- [ ] C.1 `features/offline.py`: velocity via searchsorted+cumsum,
      shift/cumcount family, expanding-median ratio, log-amount
      z-score, distinct-count sliding window, geo features
- [ ] C.2 Dataset-hash guard: refuse to build if the canonical
      frame's hash differs from the split manifest's
- [ ] C.3 Build report JSON (rows, wall time, null rates, schema
      version, dataset hash); `scripts/build_features.py` CLI

## D. Online path

- [ ] D.1 `features/online.py`: request + store → feature vector via
      shared definitions; append-after-score helper for replay

## E. Tests (leakage + parity are the point)

- [ ] E.1 Hand-computed values: crafted 2-card frame, every feature
      asserted against manually derived numbers
- [ ] E.2 Current-row exclusion: velocity/novelty/depth never count
      the transaction itself; first merchant use = novel, second = not
- [ ] E.3 Same-timestamp rows do not see each other (both paths)
- [ ] E.4 Future-invariance: appending future rows / shuffling future
      labels leaves earlier features bit-identical
- [ ] E.5 Parity: full fixture replay online vs. offline, float
      tolerance 1e-9 relative, all `fs-1` columns
- [ ] E.6 Window boundary: prior txn exactly 24h old excluded from
      24h window, included in 7d window

## F. Real-data verification and closing

- [ ] F.1 Offline build on real 1.85M rows: wall time vs. 10-min
      budget, null rates, fraud-vs-legit medians sanity report
      (velocity, amount ratio/z, novelty, night/online shares)
- [ ] F.2 Sampled online replay on real rows (seeded store) matches
      offline features within tolerance
- [ ] F.3 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded; benchmark-gate outcomes for
      Decisions 1/3 recorded with measurements
- [ ] F.4 Commit with receipts; report gate to author before
      proposing Change 3; archive only on author approval
